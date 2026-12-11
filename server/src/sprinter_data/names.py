"""Name normalisation shared by the snapshot builder and the case resolver."""

from __future__ import annotations

import unicodedata


def normalise(name: str) -> str:
    """Case-, width- and whitespace-insensitive form of a station name."""
    text = unicodedata.normalize("NFKC", name).casefold().replace("\u2019", "'")
    return " ".join(text.split())
