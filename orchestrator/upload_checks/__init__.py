"""Checks of recordings before they are catalogued and of finished files before they are published. Files are only read; the one
command that writes (`make-constant`) writes a new copy into another folder. See README.md."""
from .conform import ConformError, make_constant
from .delivery import check_delivery
from .incoming import check_folder
from .model import FileReport, FolderReport, Problem
from .platforms import PLATFORMS

__all__ = ["ConformError", "make_constant", "check_delivery", "check_folder", "FileReport", "FolderReport", "Problem", "PLATFORMS"]
