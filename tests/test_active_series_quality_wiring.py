import ast
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
ACTIVE_FILTER_MODULES = (
    ROOT / "plugins" / "Premium.py",
    ROOT / "plugins" / "pmfilter.py",
)


def _function_source(module_path, function_name):
    source = module_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(module_path))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function_name:
            return ast.get_source_segment(source, node)
    raise AssertionError(f"{function_name} not found in {module_path}")


class ActiveSeriesQualityWiringTests(unittest.TestCase):
    def test_each_registered_quality_picker_uses_shared_quality_filter(self):
        for module_path in ACTIVE_FILTER_MODULES:
            with self.subTest(module=module_path.name):
                callback = _function_source(module_path, "pick_quality_callback")
                self.assertIn("_filter_files_by_quality_and_language", callback)
                self.assertNotIn("_extract_quality_from_file(f)", callback)

    def test_each_active_quality_filter_uses_episode_fallback_utility(self):
        for module_path in ACTIVE_FILTER_MODULES:
            with self.subTest(module=module_path.name):
                helper = _function_source(
                    module_path, "_filter_files_by_quality_and_language"
                )
                self.assertIn("select_episode_quality_fallback", helper)
                self.assertIn("_file_matches_language", helper)

    def test_premium_direct_picker_path_uses_shared_quality_filter(self):
        helper = _function_source(
            ROOT / "plugins" / "Premium.py", "_open_entry_results_directly"
        )
        self.assertIn("_filter_files_by_quality_and_language", helper)


if __name__ == "__main__":
    unittest.main()
