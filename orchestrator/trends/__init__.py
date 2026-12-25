"""trends: how much attention a topic gets, counted by others, and how that changed. It informs; it never picks a topic."""
from .brief import build_brief, fit, to_markdown
from .signals import FALLING, RISING, STEADY, TOO_LITTLE, UNAVAILABLE, Point, Signal, change
from .sources import EDITIONS, FetchError, daily_top, look, open_client

__all__ = ["EDITIONS", "FALLING", "FetchError", "Point", "RISING", "STEADY", "Signal", "TOO_LITTLE", "UNAVAILABLE", "build_brief", "change", "daily_top",
           "fit", "look", "open_client", "to_markdown"]
