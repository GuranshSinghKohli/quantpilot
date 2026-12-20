"""Strict news cues. A hit is a directed pattern, not a shared word.

One article is not enough to support an edge. Two independent articles are,
or one article whose confidence is already at NEWS_PROMOTE_CONFIDENCE.
This extractor assigns NEWS_CUE_CONFIDENCE, which is below that bar.
A company may gain at most NEWS_DEGREE_CAP news neighbors. GICS degree
is separate and is not counted here.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime

from app.domain.enums import RelationshipType

# One cue article. Below the single-article promotion bar.
NEWS_CUE_CONFIDENCE = 0.55
# A single article at or above this is supported. This extractor never assigns it.
NEWS_PROMOTE_CONFIDENCE = 0.85
NEWS_PROMOTE_ARTICLES = 2
# Supported news neighbors per company. GICS competitors are not part of this cap.
NEWS_DEGREE_CAP = 8

_STOP = frozenset(
    {
        "inc",
        "corp",
        "corporation",
        "company",
        "companies",
        "co",
        "group",
        "holdings",
        "holding",
        "class",
        "the",
        "and",
        "of",
        "plc",
        "ltd",
        "limited",
        "trust",
        "fund",
        "etf",
        "sa",
        "nv",
        "ag",
        "lp",
        "llc",
        "common",
        "stock",
    }
)
# Publisher labels and the words that made "invest" match almost everything.
_BOILERPLATE = re.compile(
    r"\binvesting\.com\b|\binvestors?\b|\binvestor'?s\s+business\s+daily\b",
    re.IGNORECASE,
)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_TOKEN = re.compile(r"[A-Za-z0-9]+")
# A denied or negated sentence is not evidence. Missing it is the intended bias.
_NEGATION = re.compile(r"\b(?:no|not|never|denied|denies|deny|without|n't)\b", re.IGNORECASE)
# Single-word leftovers that are ordinary English, not a company name.
_GENERIC = frozenset(
    {
        "power",
        "energy",
        "bank",
        "banks",
        "financial",
        "financials",
        "health",
        "healthcare",
        "technology",
        "technologies",
        "systems",
        "services",
        "solutions",
        "capital",
        "global",
        "national",
        "international",
        "first",
        "general",
        "united",
        "american",
        "electric",
        "gas",
        "oil",
        "water",
        "data",
        "digital",
        "network",
        "networks",
        "resources",
        "materials",
        "products",
        "industries",
        "industrial",
    }
)


@dataclass(frozen=True)
class CompanyMention:
    tickers: tuple[str, ...]
    legal_name: str


@dataclass(frozen=True)
class DirectedCue:
    relationship_type: RelationshipType
    subject_is_left: bool
    cue: str


@dataclass(frozen=True)
class SupportGroup:
    """One directed triple and the independent articles that state it."""

    subject: str
    object: str
    relationship_type: str
    articles: int
    valid_from: datetime
    confidence: float


def clean_text(text: str, publisher: str = "") -> str:
    cleaned = _BOILERPLATE.sub(" ", text or "")
    name = (publisher or "").strip()
    if len(name) >= 4:
        cleaned = re.sub(re.escape(name), " ", cleaned, flags=re.IGNORECASE)
    return cleaned


def _phrases(company: CompanyMention, other: CompanyMention) -> list[str]:
    other_tokens = {token.casefold() for token in _TOKEN.findall(other.legal_name or "")}
    phrases: list[str] = []
    for ticker in company.tickers:
        if ticker:
            phrases.append(ticker)
    legal = (company.legal_name or "").strip()
    if len(legal) >= 4:
        phrases.append(legal)
    for token in _TOKEN.findall(legal):
        folded = token.casefold()
        if len(token) < 4 or folded in _STOP or folded in _GENERIC or folded in other_tokens:
            continue
        phrases.append(token)
    unique = list(dict.fromkeys(phrases))
    unique.sort(key=len, reverse=True)
    return unique


def _mention(company: CompanyMention, other: CompanyMention) -> str | None:
    """Tickers and the full name ignore case. A single token must be capitalized.

    Otherwise 'power generation' is read as American Electric Power.
    """
    phrases = _phrases(company, other)
    if not phrases:
        return None
    loose: list[str] = []
    strict: list[str] = []
    full = (company.legal_name or "").strip()
    tickers = {ticker.casefold() for ticker in company.tickers if ticker}
    for phrase in phrases:
        if phrase.casefold() in tickers or phrase == full:
            loose.append(phrase)
        else:
            strict.append(phrase)
    parts: list[str] = []
    if loose:
        body = "|".join(re.escape(phrase) for phrase in loose)
        parts.append(rf"(?i:(?<![A-Za-z0-9])(?:{body})(?![A-Za-z0-9]))")
    if strict:
        body = "|".join(re.escape(phrase) for phrase in strict)
        parts.append(rf"(?-i:(?<![A-Za-z0-9])(?:{body})(?![A-Za-z0-9]))")
    # The outer group keeps a ticker alternative from ending the whole pattern.
    return rf"(?:{'|'.join(parts)})"


# {A} is the subject. {B} is the object. The hint skips a pattern whose
# letters are not in the sentence, so the compiled expression is not built.
_DIRECTED: tuple[tuple[RelationshipType, str, tuple[str, ...], str], ...] = (
    (RelationshipType.SUPPLIES, "supplies", ("suppl",), r"{A}\s+suppl(?:y|ies|ied)\s+(?:\w+\s+){{0,4}}(?:to\s+|for\s+)?{B}"),
    (RelationshipType.SUPPLIES, "supplier", ("supplier",), r"{A}\s+is\s+(?:a|the)\s+supplier\s+(?:of|to|for)\s+{B}"),
    (RelationshipType.CUSTOMER_OF, "customer of", ("customer",), r"{A}\s+is\s+(?:a|the)\s+(?:\w+\s+){{0,2}}customers?\s+of\s+{B}"),
    (RelationshipType.CUSTOMER_OF, "customer of", ("customer",), r"{A},?\s+(?:a|the)\s+customers?\s+of\s+{B}"),
    (RelationshipType.CUSTOMER_OF, "customer of", ("customer",), r"{B}'s\s+customers?\s+{A}"),
    (RelationshipType.CUSTOMER_OF, "customer of", ("customer",), r"{B}’s\s+customers?\s+{A}"),
    (RelationshipType.PARTNERED_WITH, "partner", ("partner",), r"{A}\s+partner(?:s|ed)?\s+with\s+{B}"),
    (RelationshipType.PARTNERED_WITH, "partnership", ("partner",), r"{A}\s+partnership\s+with\s+{B}"),
    (RelationshipType.PARTNERED_WITH, "partnership", ("partner",), r"partnership\s+between\s+{A}\s+and\s+{B}"),
    (RelationshipType.PARTNERED_WITH, "alliance", ("alliance",), r"{A}\s+alliance\s+with\s+{B}"),
    (RelationshipType.INVESTED_IN, "invested in", ("invest",), r"{A}\s+invest(?:s|ed|ing)\s+in\s+{B}"),
    (RelationshipType.INVESTED_IN, "investment in", ("invest",), r"{A}\s+(?:'s\s+)?investment\s+in\s+{B}"),
    (
        RelationshipType.INVESTED_IN,
        "stake in",
        ("stake",),
        r"{A}\s+(?:has\s+|have\s+|holds\s+|hold\s+)?(?:a\s+|an\s+)?(?:\d+(?:\.\d+)?%\s+)?stake\s+in\s+{B}",
    ),
    (RelationshipType.ACQUIRED, "acquired", ("acquir",), r"{A}\s+acquir(?:e|es|ed|ing)\s+{B}"),
    (RelationshipType.ACQUIRED, "acquisition of", ("acquisition",), r"{A}\s+(?:'s\s+)?acquisition\s+of\s+{B}"),
    (RelationshipType.ACQUIRED, "bought", ("bought", "purchas"), r"{A}\s+(?:bought|purchased)\s+{B}"),
    (RelationshipType.OWNS, "owns", ("owns",), r"{A}\s+owns\s+{B}"),
    (RelationshipType.OWNS, "ownership of", ("ownership",), r"{A}\s+ownership\s+of\s+{B}"),
    (RelationshipType.OWNS, "owns", ("owned",), r"{B}\s+is\s+owned\s+by\s+{A}"),
    (RelationshipType.COMPETES_WITH, "competes with", ("compet",), r"{A}\s+compet(?:e|es|ed|ing)\s+with\s+{B}"),
    (RelationshipType.COMPETES_WITH, "competitor", ("competitor",), r"{A}\s+is\s+(?:a\s+)?competitor\s+(?:of|to)\s+{B}"),
    (RelationshipType.DEVELOPS, "develops", ("develop",), r"{A}\s+develop(?:s|ed|ing)\s+{B}"),
    (RelationshipType.USES, "uses", ("uses",), r"{A}\s+uses\s+{B}"),
    (RelationshipType.USES, "using", ("using",), r"{A}\s+is\s+using\s+{B}"),
    (RelationshipType.DEPENDS_ON, "depends on", ("depends",), r"{A}\s+depends\s+on\s+{B}"),
    (RelationshipType.DEPENDS_ON, "dependent on", ("dependent",), r"{A}\s+is\s+dependent\s+on\s+{B}"),
)
_COMPILED: dict[str, re.Pattern[str]] = {}


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE.split(text) if part.strip()]


def extract_directed(
    text: str,
    left: CompanyMention,
    right: CompanyMention,
    *,
    publisher: str = "",
) -> DirectedCue | None:
    """The cue has to join these two companies inside one sentence.

    Both directions of an asymmetric cue cancel. The function then returns
    None rather than guessing. Symmetric cues keep the first stated order.
    """
    left_mention = _mention(left, right)
    right_mention = _mention(right, left)
    if left_mention is None or right_mention is None:
        return None
    found: list[DirectedCue] = []
    seen: set[tuple[str, bool]] = set()
    for sentence in _sentences(clean_text(text, publisher)):
        if _NEGATION.search(sentence):
            continue
        lowered = sentence.casefold()
        for relationship_type, cue, hints, template in _DIRECTED:
            if not any(hint in lowered for hint in hints):
                continue
            for subject_is_left, subject, obj in (
                (True, left_mention, right_mention),
                (False, right_mention, left_mention),
            ):
                pattern = template.format(A=subject, B=obj)
                compiled = _COMPILED.get(pattern)
                if compiled is None:
                    compiled = re.compile(pattern, re.IGNORECASE)
                    _COMPILED[pattern] = compiled
                if compiled.search(sentence) is None:
                    continue
                key = (relationship_type.value, subject_is_left)
                if key in seen:
                    continue
                seen.add(key)
                found.append(
                    DirectedCue(
                        relationship_type=relationship_type,
                        subject_is_left=subject_is_left,
                        cue=cue,
                    )
                )
    if not found:
        return None
    # First type in pattern order that has one direction. Two directions of
    # the same asymmetric type are a conflict.
    order = list(dict.fromkeys(item[0] for item in _DIRECTED))
    symmetric = {RelationshipType.PARTNERED_WITH, RelationshipType.COMPETES_WITH}
    for relationship_type in order:
        hits = [item for item in found if item.relationship_type == relationship_type]
        if not hits:
            continue
        directions = {item.subject_is_left for item in hits}
        if relationship_type not in symmetric and len(directions) > 1:
            continue
        return hits[0]
    return None


def assign_supported(
    groups: list[SupportGroup],
    *,
    cap: int = NEWS_DEGREE_CAP,
    existing_degree: Counter[str] | None = None,
) -> tuple[list[SupportGroup], list[SupportGroup]]:
    """Split groups into supported edges and edges that stay candidates.

    More articles win a scarce degree slot. The earlier valid_from breaks a tie.
    """
    degree: Counter[str] = Counter(existing_degree or {})
    kept: list[SupportGroup] = []
    held: list[SupportGroup] = []
    ordered = sorted(
        groups,
        key=lambda group: (
            -group.articles,
            group.valid_from,
            group.relationship_type,
            group.subject,
            group.object,
        ),
    )
    for group in ordered:
        qualifies = (
            group.articles >= NEWS_PROMOTE_ARTICLES
            or group.confidence >= NEWS_PROMOTE_CONFIDENCE
        )
        if not qualifies:
            held.append(group)
            continue
        if degree[group.subject] >= cap or degree[group.object] >= cap:
            held.append(group)
            continue
        degree[group.subject] += 1
        degree[group.object] += 1
        kept.append(group)
    return kept, held
