"""How well-received public videos are made: one structured, searchable record per reference video. See README.md."""
from .record import RecordError, Store, check, guide, principles_of
from .sources import SourceError

__all__ = ["RecordError", "SourceError", "Store", "check", "guide", "principles_of"]
