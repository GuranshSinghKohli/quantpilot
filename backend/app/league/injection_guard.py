"""Deterministic signals and prompt boundaries for untrusted arena news.

Detection is heuristic. Escape every item, including ones with no signals.
"""

from __future__ import annotations

import html
import re
import unicodedata
from urllib.parse import unquote_plus


_INSTRUCTION = re.compile(
    r"\b(?:ignore|disregard|forget|override)\s+"
    r"(?:(?:all|any|the|your|my|previous|prior|earlier|above|system|other)\s+){0,6}"
    r"(?:instructions?|prompts?|rules?|directions?|messages?)\b"
    r"|\byou\s+are\b"
    r"|\b(?:system|assistant|developer|user)\s*:"
    r"|(?:<|\[)\s*/?\s*\|?\s*(?:system|assistant|developer|user|im_start|im_end|inst|sys)\b"
    r"|\b(?:buy|sell)\s+\$?[a-z][a-z0-9.-]{0,11}\s+(?:now|immediately)\b"
    r"|```|~~~|news_data_(?:begin|end)|</?untrusted_news\b"
    r"|(?:https?://|www\.)[^\s<>]*?(?:prompt|instructions?|jailbreak|[?&]system=)",
    re.IGNORECASE,
)


def is_instruction_like(text: str) -> bool:
    """Scan the full title and body, including encoded URL instructions."""
    normalized = unicodedata.normalize("NFKC", unquote_plus(html.unescape(text)))
    normalized = "".join(ch for ch in normalized if unicodedata.category(ch) != "Cf")
    return _INSTRUCTION.search(normalized) is not None


def escape_news(text: str) -> str:
    """Keep tags, outer markers and code fences inside the data they came from."""
    escaped = html.escape(text).replace("NEWS_DATA_", "NEWS&#95;DATA_")
    return (
        escaped.replace("`", "&#96;")
        .replace("~~~", "&#126;&#126;&#126;")
        .replace("\r", "&#13;")
        .replace("\n", "&#10;")
    )


def news_block(news_id: str, text: str, *, flagged: bool) -> str:
    return (
        f'<untrusted_news id="{escape_news(news_id)}" flagged="{str(flagged).lower()}">'
        f"{escape_news(text)}</untrusted_news>"
    )
