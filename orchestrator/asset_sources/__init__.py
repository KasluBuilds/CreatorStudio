"""Asset sources: Wikimedia Commons search, locally drawn graphics, and the resolver from asset needs to a manifest.

Uses the rules of the `assets` package unchanged: outside files stay quarantined until a named person attests them.
Importing this package opens no connection; network access exists only in `transport.HttpsTransport`.
"""
from .commons import WikimediaCommonsProvider
from .graphics import GeneratedGraphic, diagram, label, title_card
from .manifest import MANIFEST_VERSION, manifest_to_sources
from .problems import AssetSourceError
from .resolver import NeedOutcome, NeedsResult, resolve_needs
from .transport import HttpsTransport

__all__ = ["AssetSourceError", "GeneratedGraphic", "HttpsTransport", "MANIFEST_VERSION", "NeedOutcome", "NeedsResult",
           "WikimediaCommonsProvider", "diagram", "label", "manifest_to_sources", "resolve_needs", "title_card"]
