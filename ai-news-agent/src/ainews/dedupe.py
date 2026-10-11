"""Two-stage de-duplication: exact (canonical URL hash, done in DB) + fuzzy title match."""
from __future__ import annotations

from rapidfuzz import fuzz, process


def find_near_duplicate(title_normalised: str, recent: dict[int, str], threshold: int = 82) -> int | None:
    """Return id of an already stored article about the same story, else None.

    Uses token_sort_ratio, which is robust to word re-ordering but stricter than
    token_set_ratio (which over-matches when one title is a subset of another).
    """
    if len(title_normalised) < 15 or not recent:
        return None
    hit = process.extractOne(
        title_normalised, recent, scorer=fuzz.token_sort_ratio, score_cutoff=threshold
    )
    return int(hit[2]) if hit else None
