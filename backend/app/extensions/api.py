"""What the routes of an extension may use of Nightglass."""

from app.api.deps import DbDep
from app.core.errors import Conflict, Invalid, NotFound, Unavailable

__all__ = ["Conflict", "DbDep", "Invalid", "NotFound", "Unavailable"]
