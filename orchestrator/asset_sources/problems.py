"""The one exception type of this package: a stable code plus a message a person can read."""
from __future__ import annotations


class AssetSourceError(Exception):
    def __init__(self, code: str, message: str = ""):
        self.code, self.message = code, message
        super().__init__(f"{code}: {message}" if message else code)
