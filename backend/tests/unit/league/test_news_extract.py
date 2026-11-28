"""Strict cue patterns. No database and no network."""

from datetime import datetime, timezone

from app.domain.enums import RelationshipType
from app.league.news_extract import (
    NEWS_CUE_CONFIDENCE,
    NEWS_DEGREE_CAP,
    NEWS_PROMOTE_CONFIDENCE,
    CompanyMention,
    SupportGroup,
    assign_supported,
    extract_directed,
)

LEFT = CompanyMention(("NVDA",), "NVIDIA Corp")
RIGHT = CompanyMention(("TSM",), "Taiwan Semiconductor")
WHEN = datetime(2026, 6, 1, tzinfo=timezone.utc)


def test_customer_cue_is_directional_and_same_sentence():
    hit = extract_directed("NVIDIA is a customer of Taiwan Semiconductor.", LEFT, RIGHT)
    assert hit is not None
    assert hit.relationship_type == RelationshipType.CUSTOMER_OF
    assert hit.subject_is_left is True
    flipped = extract_directed("TSMC's customer NVIDIA.", CompanyMention(("TSM",), "TSMC"), LEFT)
    assert flipped is not None
    assert flipped.subject_is_left is False
    assert flipped.relationship_type == RelationshipType.CUSTOMER_OF
    split = extract_directed(
        "NVIDIA is a customer of TSMC. AMD reported earnings.",
        LEFT,
        CompanyMention(("AMD",), "Advanced Micro Devices"),
    )
    assert split is None


def test_boilerplate_and_lookalikes_are_not_edges():
    assert (
        extract_directed(
            "Investing.com investors discuss NVIDIA and Taiwan Semiconductor.",
            LEFT,
            RIGHT,
            publisher="Investing.com",
        )
        is None
    )
    assert extract_directed("NVIDIA opened an investigation into Taiwan Semiconductor.", LEFT, RIGHT) is None
    assert extract_directed("NVIDIA is independent of Taiwan Semiconductor.", LEFT, RIGHT) is None
    assert extract_directed("NVIDIA published a supplement about Taiwan Semiconductor.", LEFT, RIGHT) is None
    assert extract_directed("NVIDIA is competent and Taiwan Semiconductor is too.", LEFT, RIGHT) is None
    assert extract_directed("", LEFT, RIGHT) is None
    assert (
        extract_directed(
            "A rumored Starbucks acquisition of Chipotle was quickly denied.",
            CompanyMention(("SBUX",), "Starbucks"),
            CompanyMention(("CMG",), "Chipotle Mexican Grill"),
        )
        is None
    )
    assert (
        extract_directed(
            "GEV supplies equipment for power generation, while AEP is a utility.",
            CompanyMention(("GEV",), "GE Vernova"),
            CompanyMention(("AEP",), "American Electric Power"),
        )
        is None
    )


def test_supply_direction_follows_the_sentence():
    hit = extract_directed("NVIDIA supplies wafers to Taiwan Semiconductor.", LEFT, RIGHT)
    assert hit is not None
    assert hit.relationship_type == RelationshipType.SUPPLIES
    assert hit.subject_is_left is True
    reverse = extract_directed("Taiwan Semiconductor supplies wafers to NVIDIA.", LEFT, RIGHT)
    assert reverse is not None
    assert reverse.subject_is_left is False


def test_one_article_stays_a_candidate_and_degree_is_capped():
    lone = SupportGroup("A", "B", "SUPPLIES", 1, WHEN, NEWS_CUE_CONFIDENCE)
    pair = SupportGroup("A", "C", "SUPPLIES", 2, WHEN, NEWS_CUE_CONFIDENCE)
    kept, held = assign_supported([lone, pair], cap=NEWS_DEGREE_CAP)
    assert kept == [pair]
    assert held == [lone]
    high = SupportGroup("A", "D", "OWNS", 1, WHEN, NEWS_PROMOTE_CONFIDENCE)
    kept, held = assign_supported([high], cap=NEWS_DEGREE_CAP)
    assert kept == [high]
    assert held == []
    groups = [
        SupportGroup("HUB", f"N{index}", "SUPPLIES", 2, WHEN, NEWS_CUE_CONFIDENCE)
        for index in range(NEWS_DEGREE_CAP + 1)
    ]
    kept, held = assign_supported(groups, cap=NEWS_DEGREE_CAP)
    assert len(kept) == NEWS_DEGREE_CAP
    assert len(held) == 1
