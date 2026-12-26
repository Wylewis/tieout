"""Models the agent runs on, named `provider:model`.

- `anthropic:claude-haiku-5-5`: the Anthropic API. With no ANTHROPIC_API_KEY the client signs in
  with the `ant auth login` profile.
- `ollama:qwen3.5:9b`: a local model served by Ollama ($0).
- `replay:<path>.messages.json`: the model responses of a saved run, in order. No model is
  called; the tools run again (offline from the SEC cache).
- `replay:<directory>`: saved runs of many questions (`*.messages.json`), each replayed when
  its question is asked: a whole eval run, offline (the CI eval smoke).

Every model runs through the same agent loop, so differences between them are the models'.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    UserPromptPart,
)
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.settings import ModelSettings

from tieout.config import Settings
from tieout.errors import ConfigError

PROVIDERS = ("anthropic", "ollama", "replay")
MAX_OUTPUT_TOKENS = 4096


@dataclass(frozen=True)
class Backend:
    spec: str  # provider:model, as given
    model: Model
    settings: ModelSettings
    priced: bool  # list prices are known, so a cost limit can be enforced
    free: bool  # runs locally or replays: costs nothing


def require_agent_extra() -> None:
    try:
        import pydantic_ai  # noqa: F401, PLC0415 - probe for the optional dependency
    except ImportError as err:  # pragma: no cover - the extra is installed in dev and CI
        msg = "the agent needs the agent extra: uv sync --extra agent"
        raise ConfigError(msg) from err


def _anthropic(name: str, settings: Settings) -> Backend:
    from anthropic import AsyncAnthropic  # noqa: PLC0415 - optional dependency
    from pydantic_ai.models.anthropic import (  # noqa: PLC0415
        AnthropicModel,
        AnthropicModelSettings,
    )
    from pydantic_ai.providers.anthropic import AnthropicProvider  # noqa: PLC0415

    key = settings.anthropic_api_key
    client = AsyncAnthropic(api_key=key.get_secret_value()) if key else AsyncAnthropic()
    model = AnthropicModel(name, provider=AnthropicProvider(anthropic_client=client))
    model_settings = AnthropicModelSettings(
        max_tokens=MAX_OUTPUT_TOKENS,
        # The automatic breakpoint follows the conversation as it grows; the one on the system
        # prompt (after the tools) lets the next question reuse tools and instructions.
        anthropic_cache=True,
        anthropic_cache_instructions=True,
    )
    return Backend(f"anthropic:{name}", model, model_settings, priced=True, free=False)


def _ollama(name: str, settings: Settings) -> Backend:
    from pydantic_ai.models.openai import OpenAIChatModel  # noqa: PLC0415 - optional dependency
    from pydantic_ai.providers.ollama import OllamaProvider  # noqa: PLC0415

    model = OpenAIChatModel(name, provider=OllamaProvider(base_url=settings.ollama_base_url))
    model_settings = ModelSettings(max_tokens=MAX_OUTPUT_TOKENS)
    return Backend(f"ollama:{name}", model, model_settings, priced=False, free=True)


def replay_model(path: Path) -> FunctionModel:
    """A model that answers with a saved run's responses, one per request, in order."""
    messages = ModelMessagesTypeAdapter.validate_json(path.read_bytes())
    responses = iter([m for m in messages if isinstance(m, ModelResponse)])

    def respond(_: list[ModelMessage], __: AgentInfo) -> ModelResponse:
        try:
            return next(responses)
        except StopIteration:
            msg = f"replay: {path.name} has no more recorded responses"
            raise ConfigError(msg) from None

    return FunctionModel(respond, model_name=f"replay:{path.name}")


def _first_prompt(messages: list[ModelMessage]) -> str | None:
    """The run's opening user message: the question and the language to answer in."""
    for m in messages:
        if isinstance(m, ModelRequest):
            for part in m.parts:
                if isinstance(part, UserPromptPart) and isinstance(part.content, str):
                    return part.content
    return None


def replay_runs(directory: Path) -> FunctionModel:
    """A model that answers each question with the responses saved for it in `directory`.

    Stateless: the response to return is found from the question and the number of responses
    already in the conversation, so questions can run concurrently and a repair round, which
    continues the same conversation, gets the responses that followed."""
    recorded: dict[str, list[ModelResponse]] = {}
    for path in sorted(directory.glob("*.messages.json")):
        messages = ModelMessagesTypeAdapter.validate_json(path.read_bytes())
        prompt = _first_prompt(messages)
        if prompt is not None:
            recorded[prompt] = [m for m in messages if isinstance(m, ModelResponse)]

    def respond(messages: list[ModelMessage], _: AgentInfo) -> ModelResponse:
        prompt = _first_prompt(messages) or ""
        responses = recorded.get(prompt)
        if responses is None:
            msg = f"replay: no saved run in {directory} asks {prompt[:80]!r}"
            raise ConfigError(msg)
        n = sum(isinstance(m, ModelResponse) for m in messages)
        if n >= len(responses):
            msg = f"replay: the saved run for {prompt[:80]!r} has no more responses"
            raise ConfigError(msg)
        return responses[n]

    return FunctionModel(respond, model_name=f"replay:{directory.name}")


def build_backend(spec: str, settings: Settings) -> Backend:
    require_agent_extra()
    provider, sep, name = spec.partition(":")
    if not sep or not name:
        msg = f"model {spec!r}: use provider:model, e.g. anthropic:claude-haiku-5-5"
        raise ConfigError(msg)
    if provider == "anthropic":
        return _anthropic(name, settings)
    if provider == "ollama":
        return _ollama(name, settings)
    if provider == "replay":
        path = Path(name)
        if path.is_dir():
            return Backend(spec, replay_runs(path), ModelSettings(), priced=False, free=True)
        if not path.is_file():
            msg = f"replay: no saved run at {path}"
            raise ConfigError(msg)
        return Backend(spec, replay_model(path), ModelSettings(), priced=False, free=True)
    msg = f"unknown model provider {provider!r}: use one of {', '.join(PROVIDERS)}"
    raise ConfigError(msg)
