"""calculate: exact Decimal arithmetic over a small expression language.

The expression is parsed by Python's `ast` in eval mode and only whitelisted nodes are
evaluated: numbers, named variables, + - * / **, unary minus, parentheses and a few named
functions. There is no path to attributes, subscripts, imports, comprehensions or arbitrary
calls, and nothing is ever passed to `eval`. Number literals are read from the source text
(`Decimal("6.08")`), never through float. Every operation is recorded as a step, so a figure
derived in an answer can be re-run and each input tied out.

Why not `eval` or simpleeval: `eval` is unsafe by design, and simpleeval computes in floats and
has a history of sandbox escapes. This module is small enough to audit line by line.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import (
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)

from pydantic import BaseModel

from tieout.errors import TieOutError

MAX_EXPRESSION_CHARS = 1_000
MAX_NODES = 300  # also bounds the number of recorded steps
MAX_DEPTH = 100  # recursion stays far below Python's limit
MAX_EXPONENT = Decimal(100)
MAX_VARIABLES = 50

# 34 significant digits (IEEE decimal128). Results beyond 1e999 or below 1e-999 are errors,
# which bounds the cost of any single operation.
CONTEXT = Context(
    prec=34,
    rounding=ROUND_HALF_EVEN,
    Emax=999,
    Emin=-999,
    traps=[InvalidOperation, DivisionByZero, Overflow],
)

_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_BINARY: dict[type[ast.operator], tuple[str, Callable[[Decimal, Decimal], Decimal]]] = {
    ast.Add: ("+", lambda a, b: a + b),
    ast.Sub: ("-", lambda a, b: a - b),
    ast.Mult: ("*", lambda a, b: a * b),
    ast.Div: ("/", lambda a, b: a / b),
    ast.Pow: ("**", lambda a, b: a**b),
}
_PERCENT_HINT = "Write percentages as numbers (12.5 or 0.125), not with %."


class CalcError(TieOutError):
    """The expression is not allowed or cannot be evaluated. The message says why."""

    def __init__(self, message: str, *, hints: list[str] | None = None) -> None:
        super().__init__(message)
        self.hints = hints or []


class CalcStep(BaseModel):
    operation: str  # "391035000000 - 383285000000"
    result: Decimal


class CalcResult(BaseModel):
    expression: str
    variables: dict[str, Decimal]
    value: Decimal
    steps: list[CalcStep]


# ---------------------------------------------------------------------------------------------
# Functions
# ---------------------------------------------------------------------------------------------


def _pct_change(old: Decimal, new: Decimal) -> Decimal:
    if old == 0:
        raise CalcError("pct_change: the old value is zero")
    return (new - old) / abs(old) * 100


def _cagr(start: Decimal, end: Decimal, years: Decimal) -> Decimal:
    if start <= 0 or end <= 0 or years <= 0:
        raise CalcError("cagr: start, end and years must all be positive")
    return ((end / start) ** (1 / years) - 1) * 100


def _round(x: Decimal, places: Decimal = Decimal(0)) -> Decimal:
    if places != places.to_integral_value() or abs(places) > 12:
        raise CalcError("round: places must be a whole number between -12 and 12")
    return x.quantize(Decimal(1).scaleb(-int(places)), rounding=ROUND_HALF_UP)


def _avg(*xs: Decimal) -> Decimal:
    return sum(xs, Decimal(0)) / len(xs)


@dataclass(frozen=True)
class _Function:
    fn: Callable[..., Decimal]
    min_args: int
    max_args: int | None  # None: any number


FUNCTIONS: dict[str, _Function] = {
    "abs": _Function(abs, 1, 1),
    "round": _Function(_round, 1, 2),
    "min": _Function(lambda *xs: min(xs), 1, None),
    "max": _Function(lambda *xs: max(xs), 1, None),
    "sum": _Function(lambda *xs: sum(xs, Decimal(0)), 1, None),
    "avg": _Function(_avg, 1, None),
    "pct_change": _Function(_pct_change, 2, 2),
    "cagr": _Function(_cagr, 3, 3),
}
FUNCTION_HELP = (
    "abs(x), round(x, places=0) (half up), min(...), max(...), sum(...), avg(...), "
    "pct_change(old, new) = (new - old) / |old| * 100, "
    "cagr(start, end, years) = ((end / start) ** (1 / years) - 1) * 100"
)


def _call(name: str, args: tuple[Decimal, ...]) -> Decimal:
    f = FUNCTIONS[name]
    if len(args) < f.min_args or (f.max_args is not None and len(args) > f.max_args):
        if f.max_args is None:
            expected = f"{f.min_args} or more"
        elif f.max_args == f.min_args:
            expected = str(f.min_args)
        else:
            expected = f"{f.min_args} to {f.max_args}"
        raise CalcError(f"{name}() takes {expected} arguments, got {len(args)}")
    return f.fn(*args)


# ---------------------------------------------------------------------------------------------
# Validation: walk the tree once before evaluating anything
# ---------------------------------------------------------------------------------------------

_PLAIN = (ast.Expression, ast.Name, ast.Load, ast.operator, ast.unaryop)


def _check_node(node: ast.AST, source: str) -> None:
    if isinstance(node, _PLAIN):
        return
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, int | float):
            raise CalcError(f"not a number: {ast.get_source_segment(source, node)!r}")
    elif isinstance(node, ast.BinOp):
        if type(node.op) not in _BINARY:
            raise CalcError(
                "unsupported operator",
                hints=[f"Use + - * / ** and parentheses. {_PERCENT_HINT}"],
            )
    elif isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, ast.USub | ast.UAdd):
            raise CalcError(f"{type(node.op).__name__} is not allowed in an expression")
    elif isinstance(node, ast.Call):
        name = node.func.id if isinstance(node.func, ast.Name) else None
        if name not in FUNCTIONS:
            raise CalcError("only these functions are allowed", hints=[FUNCTION_HELP])
        if node.keywords:
            raise CalcError(f"{name}() takes positional arguments only", hints=[FUNCTION_HELP])
    elif isinstance(node, ast.Tuple):
        raise CalcError(
            "a comma outside a function call",
            hints=["Write numbers without thousands separators: 1234567, not 1,234,567."],
        )
    else:
        raise CalcError(f"{type(node).__name__} is not allowed in an expression")


def _check_tree(tree: ast.Expression, source: str) -> None:
    nodes = 0
    stack: list[tuple[ast.AST, int]] = [(tree, 0)]
    while stack:
        node, depth = stack.pop()
        nodes += 1
        if nodes > MAX_NODES or depth > MAX_DEPTH:
            raise CalcError("expression too large or too deeply nested")
        _check_node(node, source)
        stack.extend((child, depth + 1) for child in ast.iter_child_nodes(node))


def _variables(raw: Mapping[str, Decimal | int | str] | None) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for name, value in (raw or {}).items():
        if not _NAME_RE.match(name) or name in FUNCTIONS:
            raise CalcError(f"invalid variable name {name!r}")
        try:
            number = value if isinstance(value, Decimal) else Decimal(str(value).strip())
        except InvalidOperation:
            raise CalcError(f"variable {name!r} is not a number: {value!r}") from None
        if not number.is_finite():
            raise CalcError(f"variable {name!r} must be a finite number")
        out[name] = number
    if len(out) > MAX_VARIABLES:
        raise CalcError(f"at most {MAX_VARIABLES} variables")
    return out


# ---------------------------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------------------------


def _fmt(x: Decimal) -> str:
    return format(x, "f") if -30 < x.adjusted() < 30 else str(x)


class _Evaluator:
    def __init__(self, source: str, env: dict[str, Decimal]) -> None:
        self.source = source
        self.env = env
        self.steps: list[CalcStep] = []

    def record(self, operation: str, result: Decimal) -> Decimal:
        self.steps.append(CalcStep(operation=operation, result=result))
        return result

    def ev(self, node: ast.AST) -> Decimal:
        match node:
            case ast.Expression(body=body):
                return self.ev(body)
            case ast.Constant():
                literal = ast.get_source_segment(self.source, node) or ""
                try:
                    return Decimal(literal)
                except InvalidOperation:
                    raise CalcError(f"not a decimal number: {literal!r}") from None
            case ast.Name(id=name):
                if name not in self.env:
                    known = ", ".join(self.env) or "none"
                    raise CalcError(f"unknown variable {name!r}", hints=[f"Variables: {known}."])
                return self.env[name]
            case ast.UnaryOp(op=op, operand=operand):
                value = self.ev(operand)
                return -value if isinstance(op, ast.USub) else value
            case ast.BinOp(left=left, op=op, right=right):
                symbol, fn = _BINARY[type(op)]
                a, b = self.ev(left), self.ev(right)
                if isinstance(op, ast.Pow) and abs(b) > MAX_EXPONENT:
                    raise CalcError(f"exponent {_fmt(b)} is larger than {MAX_EXPONENT}")
                return self.record(f"{_fmt(a)} {symbol} {_fmt(b)}", fn(a, b))
            case ast.Call(func=ast.Name(id=name), args=args):
                values = tuple(self.ev(a) for a in args)
                result = _call(name, values)
                return self.record(f"{name}({', '.join(_fmt(v) for v in values)})", result)
        raise CalcError(f"{type(node).__name__} is not allowed")  # pragma: no cover


def calculate(
    expression: str, variables: Mapping[str, Decimal | int | str] | None = None
) -> CalcResult:
    """Evaluate `expression` exactly. Raises CalcError with a reason the caller can act on."""
    source = expression.strip()
    if not source:
        raise CalcError("empty expression")
    if len(source) > MAX_EXPRESSION_CHARS:
        raise CalcError(f"expression longer than {MAX_EXPRESSION_CHARS} characters")
    env = _variables(variables)
    try:
        tree = ast.parse(source, mode="eval")
    except SyntaxError as err:
        hints = ["Use numbers, variable names, + - * / ** and parentheses."]
        if "%" in source:
            hints.append(_PERCENT_HINT)
        raise CalcError(f"not a valid expression: {err.msg}", hints=hints) from None
    _check_tree(tree, source)

    evaluator = _Evaluator(source, env)
    with localcontext(CONTEXT):
        try:
            value = evaluator.ev(tree) + 0  # `+ 0` applies the context precision to a literal
        except DivisionByZero:
            raise CalcError("division by zero") from None
        except Overflow:
            raise CalcError("result too large") from None
        except InvalidOperation:
            raise CalcError(
                "invalid operation (for example a fractional power of a negative number)"
            ) from None
    return CalcResult(expression=source, variables=env, value=value, steps=evaluator.steps)
