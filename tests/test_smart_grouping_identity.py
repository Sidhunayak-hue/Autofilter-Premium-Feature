import ast
import difflib
import re
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


def _load_active_functions():
    source = (ROOT / "plugins" / "Premium.py").read_text(encoding="utf-8")
    tree = ast.parse(source, filename="plugins/Premium.py")
    wanted = {"build_search_entries", "_file_matches_entry"}
    nodes = [
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in wanted
    ]
    namespace = {
        "re": re,
        "difflib": difflib,
        "compact_title_key": lambda value: re.sub(
            r"[^a-z0-9]", "", re.sub(
                r"[^a-z0-9]+", " ", str(value or "").casefold()
            )
        ),
        "parse_file_entry": lambda file: file.info,
        "_extract_file_season": lambda file: file.info.get("season"),
        "simplify_search_query": lambda value: re.sub(
            r"[^a-z0-9]+", " ", str(value or "").casefold()
        ).strip(),
        "resolve_verified_alias": _resolve_alias,
        "matches_requested_title_year": _matches_requested_title_year,
        "matches_catalogue_entry_identity": _matches_catalogue_entry_identity,
        "sort_episode_files": lambda files: list(files),
    }
    module = ast.Module(body=nodes, type_ignores=[])
    exec(compile(ast.fix_missing_locations(module), "plugins/Premium.py", "exec"), namespace)
    return namespace


def _resolve_alias(value):
    normalized = re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()
    if normalized in {
        "salaar", "salaar part 1 ceasefire", "salaar part one ceasefire",
        "salaar part 1", "salaar part one",
    }:
        return {"title": "Salaar", "source": "verified_alias", "score": 1.0}
    return None


def _matches_requested_title_year(
    query_title, query_year, file_title, file_year, *,
    allow_missing_file_year=False, ignore_conflicting_file_year=False,
):
    if query_year and file_year and str(query_year) != str(file_year):
        return bool(ignore_conflicting_file_year)
    if query_year and not file_year and not allow_missing_file_year:
        return False
    query_text = str(query_title).casefold()
    file_text = str(file_title).casefold()
    compact_query = re.sub(r"[^a-z0-9]", "", query_text)
    compact_file = re.sub(r"[^a-z0-9]", "", file_text)
    return (
        query_text == file_text
        or compact_query == compact_file
        or query_text in file_text.split()
    )


def _matches_catalogue_entry_identity(
    entry_title, entry_year, file_title, file_year, *,
    allow_missing_file_year=False, ignore_conflicting_file_year=False,
):
    if str(entry_title).casefold() != str(file_title).casefold():
        return False
    if entry_year and file_year and str(entry_year) != str(file_year):
        return bool(ignore_conflicting_file_year)
    if entry_year and not file_year and not allow_missing_file_year:
        return False
    return True


def _file(title, year="", season=None, quality="720p"):
    return type("IndexedFile", (), {
        "info": {
            "title": title, "year": year, "season": season,
            "quality": quality, "file": None,
        }
    })()


class SmartGroupingIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.active = _load_active_functions()

    def test_joined_series_title_matches_split_search_and_keeps_season(self):
        files = [
            _file("VisionQuest", season=1),
            _file("VisionQuest", season=2),
        ]
        entries = self.active["build_search_entries"]("Vision Quest", files)
        self.assertEqual(len(entries), 2)
        self.assertEqual({entry["type"] for entry in entries}, {"series"})
        self.assertEqual({entry["season"] for entry in entries}, {1, 2})

    def test_movie_and_series_same_title_and_year_stay_separate(self):
        files = [
            _file("Example", "2024"),
            _file("Example", "2024", season=1),
        ]
        entries = self.active["build_search_entries"]("Example 2024", files)
        self.assertEqual({entry["type"] for entry in entries}, {"movie", "series"})
        self.assertEqual(len(entries), 2)

    def test_same_title_series_reboots_with_different_years_stay_separate(self):
        files = [
            _file("Example", "2019", season=1),
            _file("Example", "2024", season=1),
        ]
        entries = self.active["build_search_entries"]("Example", files)
        self.assertEqual(len(entries), 2)
        self.assertEqual({entry["year"] for entry in entries}, {"2019", "2024"})

    def test_movie_files_with_one_missing_year_are_grouped_safely(self):
        files = [
            _file("Raju Gari Gadhi 2", "2017"),
            _file("Raju Gari Gadhi 2", ""),
        ]
        entries = self.active["build_search_entries"]("Raju Gari Gadhi 2", files)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["year"], "2017")
        self.assertEqual(len(entries[0]["files"]), 2)
        self.assertTrue(entries[0]["allow_missing_year"])

    def test_missing_year_is_not_inferred_when_multiple_years_exist(self):
        files = [
            _file("Example", "2019"),
            _file("Example", "2024"),
            _file("Example", ""),
        ]
        entries = self.active["build_search_entries"]("Example", files)
        self.assertEqual(len(entries), 3)
        self.assertEqual({entry["year"] for entry in entries}, {"", "2019", "2024"})

    def test_verified_salaar_subtitle_variant_groups_with_canonical_movie(self):
        files = [
            _file("Salaar", "2023"),
            _file("Salaar Part 1 Ceasefire", "2023"),
        ]
        entries = self.active["build_search_entries"]("Salaar", files)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["label"], "Salaar 2023")
        self.assertEqual(len(entries[0]["files"]), 2)

    def test_selected_alias_entry_matches_both_indexed_title_variants(self):
        match = self.active["_file_matches_entry"]
        entry = {
            "type": "movie", "title": "Salaar", "year": "2023",
            "allow_missing_year": False,
        }
        self.assertTrue(match(_file("Salaar Part 1 Ceasefire", "2023"), entry))
        self.assertTrue(match(_file("Salaar", "2023"), entry))

    def test_series_selection_rejects_same_title_from_different_reboot_year(self):
        match = self.active["_file_matches_entry"]
        entry = {
            "type": "series", "title": "Example", "year": "2024",
            "season": 1,
        }
        self.assertFalse(match(_file("Example", "2019", season=1), entry))
        self.assertTrue(match(_file("Example", "", season=1), entry))
        self.assertTrue(match(_file("Example", "2024", season=1), entry))

    def test_series_season_identity_does_not_merge_with_movie_identity(self):
        files = [
            _file("Example", "2024", season=1),
            _file("Example", "2024", season=2),
            _file("Example", "2024"),
        ]
        entries = self.active["build_search_entries"]("Example 2024", files)
        self.assertEqual(len(entries), 3)
        self.assertEqual({entry["type"] for entry in entries}, {"movie", "series"})
        self.assertEqual(
            {(entry["type"], entry["season"]) for entry in entries},
            {("movie", None), ("series", 1), ("series", 2)},
        )


if __name__ == "__main__":
    unittest.main()
