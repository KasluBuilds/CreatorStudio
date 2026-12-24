"""creator_preferences: what the creator says about finished videos, and what follows from it for the next one."""
from .aspects import ASPECTS, Aspect
from .learn import Change, Preference, apply, preferences
from .store import PreferenceError, Store

__all__ = ["ASPECTS", "Aspect", "Change", "Preference", "PreferenceError", "Store", "apply", "preferences"]
