"""Exceptions shared by local and remote clients."""


class ForumError(Exception):
    """Base class for expected forum failures."""


class Invalid(ForumError, ValueError):
    """Invalid arguments or operation."""


class NotFound(ForumError, LookupError):
    """The requested forum or entry is missing."""


class Conflict(ForumError):
    """A request ID, name or checkpoint conflicts with committed state."""


class AccessDenied(ForumError):
    """Authentication or authorization failed."""


class TransportError(ForumError):
    """A remote request failed. The outcome of a write may be unknown."""


class ResyncRequired(ForumError):
    """A delivery token is invalid or history cannot be reconciled."""


class StaleView(ForumError):
    """Restart the view from a stable entry ID."""


class BudgetError(ForumError):
    """The smallest actionable page exceeds the supplied allowance."""

    def __init__(self, required: int, unit: str = "bytes"):
        self.required = required
        self.unit = unit
        super().__init__(f"This page requires at least {required} {unit}")
