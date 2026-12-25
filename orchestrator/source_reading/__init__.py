"""source_reading: open the sources research has found, keep their text, take quotes from it and show where they differ."""
from .extract import Text, extract
from .kinds import source_kind
from .reading import FAILED, FETCHED, FOUND, READ, Reading, SourceState, load_page, read_sources, to_packet
from .report import build_report, save_report, to_markdown
from .statements import Amount, Difference, Statement, amounts, differences, find_statements, holds, sentences
from .web import Answer, HttpsTransport, Page, ReadError, Web, check_url, public_address

__all__ = ["Amount", "Answer", "Difference", "FAILED", "FETCHED", "FOUND", "HttpsTransport", "Page", "READ", "ReadError", "Reading",
           "SourceState", "Statement", "Text", "Web", "amounts", "build_report", "check_url", "differences", "extract", "find_statements", "holds",
           "load_page", "public_address", "read_sources", "save_report", "sentences", "source_kind", "to_markdown",
           "to_packet"]
