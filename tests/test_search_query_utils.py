import unittest

from database.search_query_utils import (
    normalize_search_punctuation,
    build_search_tokens,
    extract_multi_season_request,
    extract_requested_season,
    extract_requested_release_year,
    extract_requested_language,
    matches_requested_title_year,
    matches_catalogue_entry_identity,
    is_plausible_release_year,
    is_exact_numbered_movie_title,
)


class IndexedSearchTokenTests(unittest.TestCase):
    def test_compact_episode_marker_indexes_its_season_token(self):
        self.assertIn("s01", build_search_tokens("Dark S01E05 1080p"))
        self.assertIn("s01", build_search_tokens("Dark S01EP05 1080p"))

    def test_episode_marker_does_not_add_wrong_season_token(self):
        self.assertIn("s02", build_search_tokens("Dark S02E05 1080p"))
        self.assertNotIn("s01", build_search_tokens("Dark S02E05 1080p"))

    def test_tokens_share_query_punctuation_normalization(self):
        self.assertEqual(
            build_search_tokens("Harry Potter's Stone (2001)"),
            ["2001", "harry", "potter", "s", "stone"],
        )

    def test_tokens_merge_filename_and_caption_without_duplicates(self):
        self.assertEqual(
            build_search_tokens("Dark S01", "Dark Season 1 1080p"),
            ["1", "1080p", "dark", "s01", "season"],
        )

    def test_empty_values_produce_no_tokens(self):
        self.assertEqual(build_search_tokens(None, ""), [])


class CompactTitleIdentityTests(unittest.TestCase):
    def test_split_query_matches_joined_indexed_title(self):
        from database.search_query_utils import compact_title_key

        self.assertEqual(
            compact_title_key("Vision Quest"),
            compact_title_key("VisionQuest"),
        )

    def test_joined_query_matches_split_indexed_title(self):
        from database.search_query_utils import compact_title_key

        self.assertEqual(
            compact_title_key("HarryPotter"),
            compact_title_key("Harry Potter"),
        )

    def test_compact_title_identity_does_not_ignore_real_title_suffix(self):
        from database.search_query_utils import compact_title_key

        self.assertNotEqual(
            compact_title_key("Vision Quest"),
            compact_title_key("Vision Quest 2"),
        )


class SearchPunctuationNormalizationTests(unittest.TestCase):
    def test_straight_apostrophe_matches_indexed_separator(self):
        self.assertEqual(normalize_search_punctuation("Harry Potter and the Philosopher's Stone 2001"), "harry potter and the philosopher s stone 2001")

    def test_curly_apostrophe_matches_indexed_separator(self):
        self.assertEqual(normalize_search_punctuation("Harry Potter and the Philosopher’s Stone 2001"), "harry potter and the philosopher s stone 2001")

    def test_year_parentheses_are_normalized_without_losing_year(self):
        self.assertEqual(normalize_search_punctuation("The Dark Knight (2008)"), "the dark knight 2008")


class MultiSeasonParsingTests(unittest.TestCase):
    def test_quality_is_not_parsed_as_second_season(self):
        self.assertEqual(
            extract_multi_season_request("Part Timers S01 1080p"),
            ([], "Part Timers S01 1080p"),
        )

    def test_explicit_syntax_multi_season(self):
        self.assertEqual(
            extract_multi_season_request("Part Timers S01 S02"),
            ([1, 2], "Part Timers"),
        )

    def test_named_multi_season_syntax(self):
        self.assertEqual(
            extract_multi_season_request("Loki Seasons 1 and 2"),
            ([1, 2], "Loki"),
        )


class RequestedSeasonParsingTests(unittest.TestCase):
    def test_single_season_survives_getfile_slug_normalization(self):
        self.assertEqual(extract_requested_season("/start getfile-Bridgerton-S04-q1080p"), 4)

    def test_named_season_survives_getfile_slug_normalization(self):
        self.assertEqual(extract_requested_season("/start getfile-Bridgerton-Season-04-1080p"), 4)

    def test_episode_marker_is_not_misread_as_a_bare_season(self):
        self.assertIsNone(extract_requested_season("/start getfile-Bridgerton-S04E11-1080p"))

    def test_quality_digits_are_not_seasons(self):
        self.assertIsNone(extract_requested_season("/start getfile-Bridgerton-1080p"))

    def test_plain_trailing_number_is_a_season_shorthand(self):
        self.assertEqual(extract_requested_season("Vadhandhi 2"), 2)

    def test_plain_trailing_season_number_survives_slug_normalization(self):
        self.assertEqual(extract_requested_season("/start getfile-Vadhandhi-2"), 2)

    def test_numbered_movie_chapter_is_not_a_season(self):
        self.assertIsNone(extract_requested_season("Lokah Chapter 1"))
        self.assertIsNone(extract_requested_season("Lokah-Chapter-1"))

    def test_numbered_parts_volumes_books_and_episodes_are_not_seasons(self):
        for query in (
            "Movie Part 2",
            "Saga Volume 3",
            "Novel Book 1",
            "Series Episode 4",
            "Special EP 2",
        ):
            with self.subTest(query=query):
                self.assertIsNone(extract_requested_season(query))

    def test_explicit_season_marker_still_wins_after_numbered_word(self):
        self.assertEqual(extract_requested_season("Lokah Chapter 1 Season 2"), 2)
        self.assertEqual(extract_requested_season("Dark S02"), 2)

    def test_release_year_is_not_a_season(self):
        self.assertIsNone(extract_requested_season("Call 2020"))


class NumberedMovieSeasonDisambiguationTests(unittest.TestCase):
    def test_exact_numbered_movie_title_overrides_bare_season_shorthand(self):
        self.assertTrue(
            is_exact_numbered_movie_title("Jailer 2", "Jailer 2", None)
        )

    def test_numbered_movie_title_does_not_match_unrelated_movie(self):
        self.assertFalse(
            is_exact_numbered_movie_title("Jailer 2", "Jailer", None)
        )

    def test_short_sequel_query_matches_numbered_chapter_filename(self):
        self.assertTrue(
            is_exact_numbered_movie_title("KGF 2", "KGF Chapter 2", None)
        )

    def test_short_sequel_query_matches_numbered_part_filename(self):
        self.assertTrue(
            is_exact_numbered_movie_title("Movie 2", "Movie Part 2", None)
        )

    def test_chapter_alias_does_not_match_different_installment(self):
        self.assertFalse(
            is_exact_numbered_movie_title("KGF 2", "KGF Chapter 1", None)
        )

    def test_chapter_alias_does_not_match_unrelated_title(self):
        self.assertFalse(
            is_exact_numbered_movie_title("KGF 2", "KGF Chapter 2 Tribute", None)
        )

    def test_numbered_series_candidate_does_not_override_season_shorthand(self):
        self.assertFalse(
            is_exact_numbered_movie_title("Vadhandhi 2", "Vadhandhi", 2)
        )

    def test_non_numbered_query_is_not_a_numbered_movie_title(self):
        self.assertFalse(
            is_exact_numbered_movie_title("Jailer", "Jailer", None)
        )


class CatalogueEntryIdentityTests(unittest.TestCase):
    def test_year_qualified_picker_rejects_missing_file_year(self):
        self.assertFalse(
            matches_catalogue_entry_identity("dark", "2017", "dark", "")
        )

    def test_year_qualified_picker_rejects_conflicting_year(self):
        self.assertFalse(
            matches_catalogue_entry_identity("dark", "2017", "dark", "2020")
        )

    def test_year_qualified_picker_accepts_exact_title_and_year(self):
        self.assertTrue(
            matches_catalogue_entry_identity("dark", "2017", "dark", "2017")
        )

    def test_unqualified_picker_does_not_require_a_year(self):
        self.assertTrue(
            matches_catalogue_entry_identity("dark", "", "dark", "")
        )

    def test_series_picker_allows_missing_episode_year(self):
        self.assertTrue(
            matches_catalogue_entry_identity(
                "dark", "2017", "dark", "", allow_missing_file_year=True
            )
        )

    def test_series_picker_matches_title_when_catalogue_title_includes_year(self):
        self.assertTrue(
            matches_catalogue_entry_identity(
                "dark 2017", "2017", "dark", "",
                allow_missing_file_year=True,
            )
        )

    def test_series_picker_matches_title_and_year_when_file_has_year(self):
        self.assertTrue(
            matches_catalogue_entry_identity(
                "dark 2017", "2017", "dark", "2017",
                allow_missing_file_year=True,
            )
        )

    def test_series_picker_still_rejects_conflicting_episode_year(self):
        self.assertFalse(
            matches_catalogue_entry_identity(
                "dark", "2017", "dark", "2020", allow_missing_file_year=True
            )
        )

    def test_movie_picker_still_rejects_missing_file_year_by_default(self):
        self.assertFalse(
            matches_catalogue_entry_identity("dark", "2017", "dark", "")
        )


class YearQualifiedIdentityTests(unittest.TestCase):
    def test_same_title_without_filename_year_is_rejected_as_ambiguous(self):
        self.assertFalse(matches_requested_title_year("joker", "2019", "joker", ""))

    def test_other_title_containing_dark_is_rejected(self):
        self.assertFalse(matches_requested_title_year("dark", "2017", "dark matter", ""))

    def test_conflicting_known_year_is_rejected(self):
        self.assertFalse(matches_requested_title_year("dark", "2017", "dark", "2020"))

    def test_series_episode_without_filename_year_is_allowed_when_selected(self):
        self.assertTrue(matches_requested_title_year(
            "dark", "2017", "dark", "", allow_missing_file_year=True,
        ))

    def test_series_episode_with_conflicting_filename_year_is_rejected(self):
        self.assertFalse(matches_requested_title_year(
            "dark", "2017", "dark", "2020", allow_missing_file_year=True,
        ))

    def test_movie_without_filename_year_remains_ambiguous(self):
        self.assertFalse(matches_requested_title_year("joker", "2019", "joker", ""))

    def test_exact_title_and_year_is_allowed(self):
        self.assertTrue(matches_requested_title_year("dark", "2017", "dark", "2017"))

    def test_justice_league_2017_rejects_other_year(self):
        self.assertTrue(matches_requested_title_year(
            "justice league", "2017", "justice league", "2017",
        ))
        self.assertFalse(matches_requested_title_year(
            "justice league", "2017", "justice league", "2021",
        ))

    def test_franchise_subtitle_with_exact_year_is_allowed(self):
        self.assertTrue(matches_requested_title_year(
            "pirates of the caribbean", "2003",
            "pirates of the caribbean the curse of the black pearl", "2003",
        ))

    def test_numbered_franchise_filename_matches_full_subtitle_and_year(self):
        self.assertTrue(matches_requested_title_year(
            "pirates caribbean curse black pearl", "2003",
            "pirates caribbean 1 curse black pearl", "2003",
        ))

    def test_numbered_franchise_filename_matches_short_title_and_year(self):
        self.assertTrue(matches_requested_title_year(
            "pirates caribbean", "2003",
            "pirates caribbean 1 curse black pearl", "2003",
        ))

    def test_numbered_franchise_filename_still_rejects_wrong_year(self):
        self.assertFalse(matches_requested_title_year(
            "pirates caribbean curse black pearl", "2003",
            "pirates caribbean 1 curse black pearl", "2006",
        ))

    def test_franchise_title_with_wrong_year_is_rejected(self):
        self.assertFalse(matches_requested_title_year(
            "the dark knight", "2008", "the dark knight rises", "2012",
        ))

    def test_roman_numeral_sequel_matches_shortened_indexed_title(self):
        self.assertTrue(matches_requested_title_year(
            "leatherface texas chainsaw massacre iii", "1990",
            "leatherface texas chainsaw massacre", "1990",
        ))

    def test_roman_numeral_sequel_still_rejects_conflicting_year(self):
        self.assertFalse(matches_requested_title_year(
            "leatherface texas chainsaw massacre iii", "1990",
            "leatherface texas chainsaw massacre", "2003",
        ))

    def test_roman_numeral_sequel_does_not_match_unrelated_extended_title(self):
        self.assertFalse(matches_requested_title_year(
            "leatherface texas chainsaw massacre iii", "1990",
            "leatherface texas chainsaw massacre remake", "1990",
        ))

    def test_cliff_booth_matches_verified_shortened_index_title(self):
        self.assertTrue(matches_requested_title_year(
            "the further mis adventures of cliff booth", "2026",
            "the further mis adventures of cliff", "2026",
        ))

    def test_cliff_booth_shortened_title_still_rejects_conflicting_year(self):
        self.assertFalse(matches_requested_title_year(
            "the further mis adventures of cliff booth", "2026",
            "the further mis adventures of cliff", "2019",
        ))

    def test_cliff_booth_shortened_title_does_not_match_extended_unrelated_title(self):
        self.assertFalse(matches_requested_title_year(
            "the further mis adventures of cliff booth", "2026",
            "the further mis adventures of cliff tribute", "2026",
        ))

    def test_generation_matches_exact_gen_abbreviation_and_year(self):
        self.assertTrue(matches_requested_title_year(
            "texas chainsaw massacre the next generation", "1994",
            "texas chainsaw massacre the next gen", "1994",
        ))

    def test_generation_match_allows_one_leading_article_in_indexed_title(self):
        self.assertTrue(matches_requested_title_year(
            "texas chainsaw massacre the next generation", "1994",
            "the texas chainsaw massacre the next gen", "1994",
        ))

    def test_generation_abbreviation_still_rejects_conflicting_year(self):
        self.assertFalse(matches_requested_title_year(
            "texas chainsaw massacre the next generation", "1994",
            "texas chainsaw massacre the next gen", "2003",
        ))

    def test_generation_does_not_match_when_subtitle_word_is_missing(self):
        self.assertFalse(matches_requested_title_year(
            "texas chainsaw massacre the next generation", "1994",
            "the texas chainsaw massacre the next", "1994",
        ))

    def test_prefixed_title_with_exact_year_is_allowed(self):
        self.assertTrue(matches_requested_title_year(
            "the dark knight", "2008", "batman the dark knight", "2008",
        ))

    def test_prefixed_title_with_wrong_year_is_rejected(self):
        self.assertFalse(matches_requested_title_year(
            "the dark knight", "2008", "batman the dark knight rises", "2012",
        ))

    def test_query_phrase_deep_inside_unrelated_title_is_rejected(self):
        self.assertFalse(matches_requested_title_year(
            "dark knight", "2008", "a tribute to the dark knight fan edit", "2008",
        ))

    def test_release_year_is_extracted_from_query(self):
        self.assertEqual(extract_requested_release_year("The Dark Knight 2008"), "2008")
        self.assertEqual(extract_requested_release_year("Avatar 2099"), "2099")
        self.assertIsNone(extract_requested_release_year("Pirates of the Caribbean"))

    def test_getfile_slug_keeps_justice_league_release_year(self):
        self.assertEqual(
            extract_requested_release_year("Justice-League-2017-telugu"),
            "2017",
        )

    def test_getfile_slug_preserves_language_constraint(self):
        self.assertEqual(
            extract_requested_language("Justice-League-2017-telugu"),
            "telugu",
        )

    def test_getfile_slug_without_language_has_no_language_constraint(self):
        self.assertIsNone(extract_requested_language("Justice-League-2017"))

    def test_far_future_year_is_rejected(self):
        self.assertFalse(is_plausible_release_year("2099", current_year=2026))

    def test_near_future_year_is_allowed(self):
        self.assertTrue(is_plausible_release_year("2027", current_year=2026))

    def test_franchise_sequel_title_keeps_all_query_tokens(self):
        self.assertTrue(matches_requested_title_year("jurassic park", "", "jurassic park iii", "2001"))


if __name__ == "__main__":
    unittest.main()
