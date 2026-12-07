"""Friendly metric names → candidate us-gaap concepts, in priority order.

Companies tag the same economic line with different concepts, and switch over time (Apple
moved from SalesRevenueNet to RevenueFromContractWithCustomerExcludingAssessedTax when
ASC 606 arrived in 2018). Lookups try candidates in order and take the first one that has a
value for the requested period. The order encodes intent: `Revenues` (total revenue) beats
`RevenueFromContract…` (contract revenue only) when a company reports both, and so does
`RegulatedAndUnregulatedOperatingRevenue`, the total operating revenues of utilities.

Candidates of one metric name one quantity. A related but different line gets its own metric:
cash and cash equivalents is neither cash alone nor the total with restricted cash (Chevron
at the end of 2025: $6,293 million, and $7,285 million with restricted cash).
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Metric:
    name: str
    candidates: tuple[str, ...]
    unit: str = "USD"
    synonyms: tuple[str, ...] = ()


_G = "us-gaap:"
_PRETAX_1 = (
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"
)
_PRETAX_2 = (
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxes"
    "MinorityInterestAndIncomeLossFromEquityMethodInvestments"
)

METRICS: tuple[Metric, ...] = (
    Metric(
        "revenue",
        (
            _G + "Revenues",
            _G + "RegulatedAndUnregulatedOperatingRevenue",
            _G + "RevenueFromContractWithCustomerExcludingAssessedTax",
            _G + "RevenueFromContractWithCustomerIncludingAssessedTax",
            _G + "SalesRevenueNet",
            _G + "SalesRevenueGoodsNet",
            _G + "SalesRevenueServicesNet",
        ),
        synonyms=(
            "revenues",
            "sales",
            "net sales",
            "total revenue",
            "total revenues",
            "net revenue",
        ),
    ),
    Metric(
        "cost_of_revenue",
        (
            _G + "CostOfRevenue",
            _G + "CostOfGoodsAndServicesSold",
            _G + "CostOfGoodsSold",
            _G + "CostOfServices",
        ),
        synonyms=("cost of sales", "cost of goods sold", "cogs"),
    ),
    Metric("gross_profit", (_G + "GrossProfit",), synonyms=("gross margin dollars",)),
    Metric(
        "operating_income",
        (_G + "OperatingIncomeLoss",),
        synonyms=("operating profit", "income from operations", "ebit"),
    ),
    Metric(
        "net_income",
        (
            _G + "NetIncomeLoss",
            _G + "ProfitLoss",
            _G + "NetIncomeLossAvailableToCommonStockholdersBasic",
        ),
        synonyms=("net earnings", "net profit", "profit"),
    ),
    Metric(
        "pretax_income",
        (
            _G + _PRETAX_1,
            _G + _PRETAX_2,
        ),
        synonyms=("income before taxes", "pre-tax income", "earnings before taxes"),
    ),
    Metric(
        "income_tax",
        (_G + "IncomeTaxExpenseBenefit",),
        synonyms=("income tax expense", "provision for income taxes", "taxes"),
    ),
    Metric(
        "eps_basic",
        (_G + "EarningsPerShareBasic",),
        unit="USD/shares",
        synonyms=("basic eps", "earnings per share basic"),
    ),
    Metric(
        "eps_diluted",
        (_G + "EarningsPerShareDiluted", _G + "EarningsPerShareBasicAndDiluted"),
        unit="USD/shares",
        synonyms=("diluted eps", "eps", "earnings per share"),
    ),
    Metric(
        "research_and_development",
        (_G + "ResearchAndDevelopmentExpense",),
        synonyms=("r&d", "research and development expense"),
    ),
    Metric(
        "sga",
        (_G + "SellingGeneralAndAdministrativeExpense",),
        synonyms=("sg&a", "selling general and administrative"),
    ),
    Metric(
        "operating_expenses",
        (_G + "OperatingExpenses", _G + "CostsAndExpenses"),
        synonyms=("opex", "total operating expenses"),
    ),
    Metric("interest_expense", (_G + "InterestExpense", _G + "InterestExpenseNonoperating")),
    Metric(
        "depreciation_amortization",
        (
            _G + "DepreciationDepletionAndAmortization",
            _G + "DepreciationAmortizationAndAccretionNet",
            _G + "DepreciationAndAmortization",
        ),
        synonyms=("d&a", "depreciation and amortization"),
    ),
    Metric("total_assets", (_G + "Assets",), synonyms=("assets",)),
    Metric("current_assets", (_G + "AssetsCurrent",), synonyms=("total current assets",)),
    Metric("total_liabilities", (_G + "Liabilities",), synonyms=("liabilities",)),
    Metric(
        "current_liabilities", (_G + "LiabilitiesCurrent",), synonyms=("total current liabilities",)
    ),
    Metric(
        "stockholders_equity",
        (
            _G + "StockholdersEquity",
            _G + "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
        ),
        synonyms=("shareholders equity", "total equity", "equity", "book value"),
    ),
    Metric(
        "cash",
        (_G + "CashAndCashEquivalentsAtCarryingValue",),
        synonyms=("cash and cash equivalents", "cash and equivalents"),
    ),
    Metric(
        "cash_and_restricted_cash",
        (_G + "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",),
        synonyms=(
            "cash, cash equivalents and restricted cash",
            "cash including restricted cash",
        ),
    ),
    Metric("inventory", (_G + "InventoryNet",), synonyms=("inventories",)),
    Metric(
        "accounts_receivable",
        (_G + "AccountsReceivableNetCurrent",),
        synonyms=("receivables", "trade receivables"),
    ),
    Metric(
        "long_term_debt",
        (_G + "LongTermDebtNoncurrent", _G + "LongTermDebt"),
        synonyms=("long-term debt", "lt debt"),
    ),
    Metric(
        "operating_cash_flow",
        (
            _G + "NetCashProvidedByUsedInOperatingActivities",
            _G + "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
        ),
        synonyms=("cash from operations", "cfo", "operating cash flow"),
    ),
    Metric(
        "capex",
        (_G + "PaymentsToAcquirePropertyPlantAndEquipment",),
        synonyms=("capital expenditures", "capital expenditure"),
    ),
    Metric(
        "dividends_per_share",
        (_G + "CommonStockDividendsPerShareDeclared", _G + "CommonStockDividendsPerShareCashPaid"),
        unit="USD/shares",
        synonyms=("dps", "dividend per share"),
    ),
    Metric(
        "shares_outstanding",
        ("dei:EntityCommonStockSharesOutstanding", _G + "CommonStockSharesOutstanding"),
        unit="shares",
        synonyms=("common shares outstanding",),
    ),
    Metric(
        "diluted_shares",
        (_G + "WeightedAverageNumberOfDilutedSharesOutstanding",),
        unit="shares",
        synonyms=("weighted average diluted shares",),
    ),
)


def _key(text: str) -> str:
    return re.sub(r"[\s_\-]+", " ", text.strip().lower())


_BY_KEY: dict[str, Metric] = {}
for _m in METRICS:
    for _alias in (_m.name, *_m.synonyms):
        _BY_KEY[_key(_alias)] = _m

_QNAME_RE = re.compile(r"^(us-gaap|dei|srt|ifrs-full|invest)[:_](\w+)$", re.I)


def metric_for(name: str) -> Metric | None:
    return _BY_KEY.get(_key(name))


def resolve_concepts(name: str) -> tuple[list[str], str | None]:
    """Candidate qualified concept names for `name`, plus the metric's default unit.

    Accepts a friendly metric ("revenue", "net income"), a qualified concept
    ("us-gaap:Revenues") or a bare us-gaap tag ("Revenues").
    """
    metric = metric_for(name)
    if metric is not None:
        return list(metric.candidates), metric.unit
    m = _QNAME_RE.match(name.strip())
    if m:
        return [f"{m.group(1).lower()}:{m.group(2)}"], None
    tag = name.strip()
    if re.fullmatch(r"[A-Za-z]\w*", tag):
        return [f"us-gaap:{tag}"], None
    msg = f"unrecognized concept {name!r}: use a metric name or a concept like us-gaap:Revenues"
    raise ValueError(msg)


def similar_concepts(available: list[str], query: str, limit: int = 8) -> list[str]:
    """Concepts whose tag shares the most words with the query (for not-found hints)."""
    tokens = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", query)
    words = {w.lower() for w in tokens if len(w) > 2} - {"gaap", "dei"}
    if not words:
        return []

    def score(qname: str) -> int:
        tag = qname.split(":", 1)[-1]
        parts = {p.lower() for p in re.findall(r"[A-Z][a-z]+|[a-z]+", tag)}
        return len(words & parts)

    scored = sorted(((score(q), q) for q in available), key=lambda t: (-t[0], len(t[1])))
    return [q for s, q in scored if s > 0][:limit]
