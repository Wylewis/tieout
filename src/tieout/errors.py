"""Exception hierarchy. Tools catch these and turn them into structured, model-readable misses."""

from __future__ import annotations


class TieOutError(Exception):
    """Base class for every error raised by TieOut."""


class ConfigError(TieOutError):
    """Missing or invalid configuration (for example, no SEC User-Agent)."""


class SecError(TieOutError):
    """Anything that went wrong talking to SEC EDGAR."""


class SecHTTPError(SecError):
    """SEC answered with an unexpected HTTP status, or the request failed after all retries."""

    def __init__(self, message: str, *, url: str, status: int | None = None) -> None:
        super().__init__(message)
        self.url = url
        self.status = status


class SecNotFoundError(SecHTTPError):
    """HTTP 404: the CIK, concept, frame or document does not exist."""


class SecAccessDeniedError(SecHTTPError):
    """HTTP 403. SEC returns it for a missing User-Agent and for exceeding 10 requests/second.

    Retrying immediately makes it worse: SEC unblocks an IP only after its request rate has
    stayed under the threshold for 10 minutes.
    """


class OfflineCacheMissError(SecError):
    """Offline mode is on and the response is not in the local cache."""

    def __init__(self, url: str) -> None:
        super().__init__(f"offline mode: {url} is not cached")
        self.url = url


class NotFoundError(TieOutError):
    """A lookup (ticker, filing, section, fact) had no match. Carries hints for the caller."""

    def __init__(self, message: str, *, hints: list[str] | None = None) -> None:
        super().__init__(message)
        self.hints = hints or []


def explain(err: Exception) -> str:
    """The error and its hints, as one text a model can act on."""
    hints: list[str] = getattr(err, "hints", [])
    return "\n".join([str(err), *(f"hint: {h}" for h in hints)])
