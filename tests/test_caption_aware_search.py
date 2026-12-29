"""Regression tests for caption-aware movie and series search metadata."""

from database.search_query_utils import (
    build_search_tokens,
    matches_requested_title_year,
)


def test_caption_tokens_include_title_and_release_year():
    tokens = build_search_tokens(
        "The Hunger Games Sunrise on the Reaping 720p",
        "The Hunger Games: Sunrise on the Reaping (2026)",
    )

    assert {"hunger", "games", "sunrise", "reaping", "2026"} <= set(tokens)


def test_movie_can_match_exact_title_when_file_year_is_missing():
    assert matches_requested_title_year(
        "the hunger games sunrise on the reaping",
        "2026",
        "the hunger games sunrise on the reaping",
        "",
        allow_missing_file_year=True,
    )


def test_explicit_conflicting_year_is_rejected_for_movie():
    assert not matches_requested_title_year(
        "the hunger games sunrise on the reaping",
        "2026",
        "the hunger games sunrise on the reaping",
        "2025",
        allow_missing_file_year=True,
    )


def test_series_can_match_episode_title_when_file_year_is_missing():
    assert matches_requested_title_year(
        "dark",
        "2017",
        "dark",
        "",
        allow_missing_file_year=True,
    )


def test_explicit_conflicting_series_year_is_rejected():
    assert not matches_requested_title_year(
        "dark",
        "2017",
        "dark",
        "2020",
        allow_missing_file_year=True,
    )


def test_movie_matches_when_telegram_filename_truncates_final_title_word():
    assert matches_requested_title_year(
        "the hunger games sunrise on the reaping",
        "2026",
        "the hunger games sunrise on the reap",
        "2026",
        allow_missing_file_year=True,
    )


def test_truncated_final_word_does_not_allow_missing_title_word():
    assert not matches_requested_title_year(
        "the hunger games sunrise on the reaping",
        "2026",
        "the hunger games sunrise on",
        "2026",
        allow_missing_file_year=True,
    )


def test_truncated_final_word_does_not_allow_unrelated_prefix():
    assert not matches_requested_title_year(
        "the hunger games sunrise on the reaping",
        "2026",
        "the hunger games sunrise on the reapocalypse",
        "2026",
        allow_missing_file_year=True,
    )


def test_series_title_match_ignores_conflicting_year_metadata():
    assert matches_requested_title_year(
        "dark",
        "2017",
        "dark",
        "2020",
        allow_missing_file_year=True,
        ignore_conflicting_file_year=True,
    )


def test_series_title_match_works_without_year_metadata():
    assert matches_requested_title_year(
        "dark",
        "2017",
        "dark",
        "",
        allow_missing_file_year=True,
        ignore_conflicting_file_year=True,
    )


def test_series_title_allows_one_character_typo_with_missing_episode_year():
    assert matches_requested_title_year(
        "moon night",
        "2022",
        "moon knight",
        "",
        allow_missing_file_year=True,
        ignore_conflicting_file_year=True,
    )


def test_movie_title_does_not_allow_one_character_typo():
    assert not matches_requested_title_year(
        "moon night",
        "2022",
        "moon knight",
        "2022",
        allow_missing_file_year=True,
    )


def test_series_title_rejects_multiple_character_typos():
    assert not matches_requested_title_year(
        "moon nite",
        "2022",
        "moon knight",
        "",
        allow_missing_file_year=True,
        ignore_conflicting_file_year=True,
    )


def test_catalogue_series_identity_can_ignore_conflicting_episode_year():
    from database.search_query_utils import matches_catalogue_entry_identity

    assert matches_catalogue_entry_identity(
        "dark", "2017", "dark", "2020",
        allow_missing_file_year=True,
        ignore_conflicting_file_year=True,
    )


def test_catalogue_movie_identity_still_rejects_conflicting_year():
    from database.search_query_utils import matches_catalogue_entry_identity

    assert not matches_catalogue_entry_identity(
        "dark", "2017", "dark", "2020",
        allow_missing_file_year=True,
    )


def test_series_year_search_accepts_close_title_with_missing_word():
    assert matches_requested_title_year(
        "orange is the black", "2019", "orange is the new black", "",
        allow_missing_file_year=True,
        ignore_conflicting_file_year=True,
    )


def test_series_year_search_accepts_typo_and_ignores_conflicting_year():
    assert matches_requested_title_year(
        "moon night", "2022", "moon knight", "2023",
        allow_missing_file_year=True,
        ignore_conflicting_file_year=True,
    )


def test_series_year_search_rejects_unrelated_title():
    assert not matches_requested_title_year(
        "dark", "2017", "dark matter", "",
        allow_missing_file_year=True,
        ignore_conflicting_file_year=True,
    )


def test_movie_year_search_still_requires_exact_title_and_year():
    assert not matches_requested_title_year(
        "orange is the black", "2019", "orange is the new black", "",
        allow_missing_file_year=True,
    )
    assert not matches_requested_title_year(
        "dark", "2017", "dark", "2020",
        allow_missing_file_year=True,
    )
