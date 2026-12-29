import ast
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


def _tree(path):
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _function(tree, name):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"{name} not found")


class SingleActiveSearchHandlerTests(unittest.TestCase):
    def test_commands_imports_only_the_active_premium_search_entrypoint(self):
        commands_path = ROOT / "plugins" / "commands.py"
        commands_tree = _tree(commands_path)
        imports = [
            (node.module, {alias.name for alias in node.names})
            for node in commands_tree.body
            if isinstance(node, ast.ImportFrom)
        ]
        premium_import = next(
            (names for module, names in imports if module == "Premium"),
            set(),
        )
        self.assertIn("auto_filter", premium_import)
        self.assertIn("record_trending_search", premium_import)
        self.assertFalse(any(module == "pmfilter" for module, _ in imports))

        premium_tree = _tree(ROOT / "plugins" / "Premium.py")
        premium_imports = []
        for node in ast.walk(premium_tree):
            if isinstance(node, ast.ImportFrom):
                premium_imports.append(
                    (node.module, {alias.name for alias in node.names})
                )
            elif isinstance(node, ast.Import):
                premium_imports.extend(
                    (alias.name, {alias.asname or alias.name.split(".")[0]})
                    for alias in node.names
                )
        self.assertFalse(any(
            module == "pmfilter" or (
                module == "plugins" and "pmfilter" in names
            ) or module == "plugins.pmfilter"
            for module, names in premium_imports
        ))

        client_tree = _tree(ROOT / "dreamxbotz" / "Bot" / "__init__.py")
        plugin_configs = [
            ast.literal_eval(keyword.value)
            for node in ast.walk(client_tree)
            if isinstance(node, ast.Call)
            for keyword in node.keywords
            if keyword.arg == "plugins" and isinstance(keyword.value, ast.Dict)
        ]
        self.assertTrue(plugin_configs)
        self.assertIn("pmfilter", plugin_configs[0].get("exclude", []))

    def test_getfile_start_route_preserves_deep_link_arguments(self):
        commands_tree = _tree(ROOT / "plugins" / "commands.py")
        start_handler = _function(commands_tree, "start")
        calls = [
            node for node in ast.walk(start_handler)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "auto_filter"
        ]
        getfile_call = next(
            (
                node for node in calls
                if any(
                    keyword.arg == "deep_link"
                    and isinstance(keyword.value, ast.Constant)
                    and keyword.value.value is True
                    for keyword in node.keywords
                )
            ),
            None,
        )
        self.assertIsNotNone(getfile_call)
        keyword_names = {keyword.arg for keyword in getfile_call.keywords}
        self.assertIn("deep_link_quality", keyword_names)

    def test_active_premium_search_handles_exact_episode_and_quality_deep_links(self):
        premium_tree = _tree(ROOT / "plugins" / "Premium.py")
        auto_filter = _function(premium_tree, "auto_filter")
        argument_names = {
            arg.arg for arg in auto_filter.args.args + auto_filter.args.kwonlyargs
        }
        self.assertIn("deep_link", argument_names)
        self.assertIn("deep_link_quality", argument_names)
        self.assertIn("initial_language", argument_names)

        calls = [
            node for node in ast.walk(auto_filter)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_run_exact_deep_link_search"
        ]
        self.assertTrue(calls)

        exact_handler = _function(premium_tree, "_run_exact_deep_link_search")
        helper_calls = {
            node.func.id
            for node in ast.walk(exact_handler)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        self.assertIn("extract_season_episode", helper_calls)
        self.assertIn("_filter_files_by_quality_and_language", helper_calls)
        deep_link_calls = [
            node for node in ast.walk(exact_handler)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "auto_filter"
        ]
        self.assertTrue(any(
            any(keyword.arg == "initial_language" for keyword in node.keywords)
            for node in deep_link_calls
        ))

    def test_premium_pagination_recovers_sessions_without_importing_legacy_plugin(self):
        premium_tree = _tree(ROOT / "plugins" / "Premium.py")
        next_page = _function(premium_tree, "next_page")
        calls = {
            node.func.id
            for node in ast.walk(next_page)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        self.assertIn("_recover_callback_search", calls)

        session_recovery = _function(premium_tree, "_recover_callback_search")
        recovery_calls = {
            node.func.id
            for node in ast.walk(session_recovery)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        self.assertIn("_load_page_session", recovery_calls)
        self.assertIn("_save_page_session", recovery_calls)

    def test_getfile_search_persists_its_pagination_state(self):
        premium_tree = _tree(ROOT / "plugins" / "Premium.py")
        auto_filter = _function(premium_tree, "auto_filter")
        calls = [
            node for node in ast.walk(auto_filter)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_save_page_session"
        ]
        self.assertTrue(calls)


if __name__ == "__main__":
    unittest.main()
