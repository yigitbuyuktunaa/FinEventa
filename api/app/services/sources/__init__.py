"""Source adapter package for multi-source filing ingestion."""

from app.services.sources.base import ParsedFiling, SourceAdapter, SourcePersistResult
from app.services.sources.exceptions import AdapterDisabledError, SourceNotFoundError
from app.services.sources.kap import KapAdapter
from app.services.sources.registry import SourceRegistry, get_registry

__all__ = [
    "AdapterDisabledError",
    "KapAdapter",
    "ParsedFiling",
    "SourceAdapter",
    "SourceNotFoundError",
    "SourcePersistResult",
    "SourceRegistry",
    "get_registry",
]
