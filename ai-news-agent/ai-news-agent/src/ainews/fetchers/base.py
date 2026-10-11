from __future__ import annotations

from abc import ABC, abstractmethod

from ..config import SourceConfig
from ..db import Database
from ..models import RawItem
from ..net import Http


class Fetcher(ABC):
    """Implement fetch() to add a new source *type*. New sources of an existing type need no code."""

    def __init__(self, source: SourceConfig):
        self.source = source

    @abstractmethod
    def fetch(self, http: Http, db: Database) -> list[RawItem]:
        """Return raw items (newest first is nice but not required). Raise on failure."""
