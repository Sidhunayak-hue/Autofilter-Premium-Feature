import ast
from pathlib import Path
import unittest

from database.search_query_utils import (
    extract_requested_language,
    matches_requested_title_year,
    normalize_search_punctuation,
    normalize_search_title_query,
)

ROOT = Path(__file__).resolve().parents[1]


class SearchMetadataFalseNegativeTests(unittest.TestCase):
    def test_release_quality_and_audio_metadata_are_removed(self):
        self.assertEqual(
            normalize_search_title_query("The Paradise 2026 HD"),
            "the paradise",
        )
        self.assertEqual(
            normalize_search_title_query("The Paradise 2026 Full HD"),
            "the paradise",
        )
        self.assertEqual(
            normalize_search_title_query("The Paradise 2026 High Definition"),
            "the paradise",
        )
        self.assertEqual(
            normalize_search_title_query("I Am Kathalan 2024 thelugu audio"),
            "i am kathalan",
        )
        self.assertEqual(
            normalize_search_title_query("Sacret Jewel all episode 2026"),
            "sacret jewel",
        )
        self.assertEqual(
            normalize_search_title_query("English Vinglish 2012"),
            "english vinglish",
        )
        self.assertEqual(
            normalize_search_title_query("Hindi Medium 2017"),
            "hindi medium",
        )

    def test_possessive_apostrophe_keeps_indexer_compatible_s_token(self):
        expected = "miss peregrine s home for peculiar children"
        self.assertEqual(
            normalize_search_punctuation("Miss Peregrine's Home for Peculiar Children"),
            expected,
        )
        self.assertEqual(
            normalize_search_title_query("Miss Peregrine's Home for Peculiar Children 2016"),
            expected,
        )

    def test_misspelled_telugu_label_is_recognized_as_language_metadata(self):
        self.assertEqual(extract_requested_language("I Am Kathalan thelugu"), "telugu")
        self.assertEqual(
            normalize_search_title_query("I Am Kathalan 2024 thelugu audio"),
            "i am kathalan",
        )

    def test_movie_article_and_volume_suffix_match_when_year_is_exact(self):
        self.assertTrue(
            matches_requested_title_year(
                "guardians of galaxy",
                "2023",
                "guardians of the galaxy vol 3",
                "2023",
            )
        )

    def test_missing_meaningful_title_word_does_not_match(self):
        self.assertFalse(
            matches_requested_title_year(
                "the mutants",
                "2020",
                "the new mutants",
                "2020",
            )
        )

    def test_wrong_release_year_still_rejects_candidate(self):
        self.assertFalse(
            matches_requested_title_year(
                "the paradise",
                "2026",
                "the paradise",
                "2025",
            )
        )


class ActivePremiumSearchWiringTests(unittest.TestCase):
    def test_bro_is_not_removed_as_conversational_noise(self):
        source = (ROOT / "plugins" / "Premium.py").read_text(encoding="utf-8")
        self.assertIn("|movie(s)?|new|latest|helo|that|find|dubbed|link|", source)
        self.assertNotRegex(source, r"\|latest\|bro\|bruh\|broh\|")

    def test_active_premium_handler_uses_shared_normalizer_and_year_rescue(self):
        source = (ROOT / "plugins" / "Premium.py").read_text(encoding="utf-8")
        tree = ast.parse(source, filename="plugins/Premium.py")
        auto_filter = next(
            node for node in tree.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "auto_filter"
        )
        calls = [
            node for node in ast.walk(auto_filter)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "normalize_search_title_query"
        ]
        self.assertGreaterEqual(len(calls), 4)
        self.assertIn("SMART_SEARCH_YEAR_CORRECTION_FALLBACK", source)
        self.assertIn("resolve_title_correction(correction_lookup_query)", source)
        self.assertIn("corrected_year_title", source)
        self.assertIn(
            "group_search = _strip_season_tokens(normalize_search_title_query(search)) or search",
            source,
        )
        self.assertIn(
            "year_query_title = simplify_search_query(_strip_season_tokens(normalize_search_title_query(db_search)))",
            source,
        )

        no_candidates = next(
            node for node in ast.walk(auto_filter)
            if isinstance(node, ast.If)
            and isinstance(node.test, ast.UnaryOp)
            and isinstance(node.test.op, ast.Not)
            and isinstance(node.test.operand, ast.Name)
            and node.test.operand.id == "candidate_pool"
        )
        self.assertFalse(any(
            isinstance(node, ast.Return) for node in ast.walk(no_candidates)
        ))

    def test_legacy_pmfilter_remains_excluded_from_runtime_plugin_loader(self):
        loader = (ROOT / "dreamxbotz" / "Bot" / "__init__.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('"root": "plugins"', loader)
        self.assertIn('"exclude": ["pmfilter"]', loader)
        commands = (ROOT / "plugins" / "commands.py").read_text(encoding="utf-8")
        self.assertIn("from .Premium import auto_filter", commands)


if __name__ == "__main__":
    unittest.main()
