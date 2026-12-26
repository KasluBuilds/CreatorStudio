"""From something seen in a reference video to a file with known rights in the asset library. See README.md."""
from .catalogue import find
from .hunt import HuntError, hunt

__all__ = ["HuntError", "find", "hunt"]
