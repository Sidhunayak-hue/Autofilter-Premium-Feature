import ast
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


def _function(path, name):
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name == name:
            return node
    raise AssertionError(f"{name} not found in {path}")


class NumberedMovieActiveSearchWiringTests(unittest.TestCase):
    def test_active_premium_handler_checks_exact_movie_before_strict_season_filter(self):
        auto_filter = _function(ROOT / "plugins" / "Premium.py", "auto_filter")
        calls = {
            node.func.id
            for node in ast.walk(auto_filter)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        self.assertIn("extract_requested_season", calls)
        self.assertIn("_fetch_candidate_files", calls)
        self.assertIn("is_exact_numbered_movie_title", calls)
        self.assertIn("_extract_file_season", calls)

    def test_active_handler_reuses_broad_candidate_pool_after_movie_override(self):
        source = (ROOT / "plugins" / "Premium.py").read_text(encoding="utf-8")
        self.assertIn("NUMBERED_MOVIE_SEASON_DISAMBIGUATION", source)
        self.assertIn("BASE_SEARCH_POOL_CACHE", source)

    def test_legacy_search_plugin_stays_excluded(self):
        loader = (ROOT / "dreamxbotz" / "Bot" / "__init__.py").read_text(
            encoding="utf-8"
        )
        commands = (ROOT / "plugins" / "commands.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('"exclude": ["pmfilter"]', loader)
        self.assertIn("from .Premium import auto_filter", commands)


if __name__ == "__main__":
    unittest.main()
