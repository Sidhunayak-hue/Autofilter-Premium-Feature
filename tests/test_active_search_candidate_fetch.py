import ast
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
ACTIVE_FILTER = ROOT / "plugins" / "Premium.py"


def _async_function(path, name):
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name == name:
            return source, node
    raise AssertionError(f"{name} not found in {path}")


class ActiveSearchCandidateFetchTests(unittest.TestCase):
    def test_active_search_fetches_candidate_pool_once_then_paginates_it(self):
        source, auto_filter = _async_function(ACTIVE_FILTER, "auto_filter")
        body = ast.get_source_segment(source, auto_filter)

        # The old flow called get_ordered_page_files() and then fetched the
        # candidate pool again. Empty searches were especially expensive
        # because _fetch_candidate_files() does not cache empty results.
        self.assertNotIn("get_ordered_page_files(", body)
        self.assertIn(
            "candidate_pool = await _fetch_candidate_files(",
            body,
        )
        self.assertIn(
            "files, offset, total_results = _paginate_files(\n"
            "                        candidate_pool, 0, settings",
            body,
        )

    def test_legacy_filter_remains_excluded_from_runtime_plugin_loading(self):
        loader = (
            ROOT / "dreamxbotz" / "Bot" / "__init__.py"
        ).read_text(encoding="utf-8")
        self.assertIn('"exclude": ["pmfilter"]', loader)


if __name__ == "__main__":
    unittest.main()
