import ast
import html
import re
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


def _load_active_title_parser():
    source = (ROOT / "plugins" / "Premium.py").read_text(encoding="utf-8")
    tree = ast.parse(source, filename="plugins/Premium.py")
    constants = {
        "SEARCH_NOISE_TOKENS",
        "QUALITY_EXTRACT_RE",
        "_ROMAN_NUMERALS_RE",
        "_RIP_COMPOUND_RE",
    }
    functions = {
        "simplify_search_query",
        "_strip_season_tokens",
        "_smart_title_case",
        "_clean_picker_source_text",
        "_extract_quality_from_file",
        "_strip_file_container_suffix",
        "parse_file_entry",
    }
    nodes = []
    for node in tree.body:
        if isinstance(node, ast.Assign):
            names = {
                target.id for target in node.targets
                if isinstance(target, ast.Name)
            }
            if names & constants:
                nodes.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name in functions:
            nodes.append(node)

    namespace = {"re": re, "html": html}
    module = ast.Module(body=nodes, type_ignores=[])
    exec(
        compile(ast.fix_missing_locations(module), "plugins/Premium.py", "exec"),
        namespace,
    )
    return namespace


class ActiveTitleConjunctionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.active = _load_active_title_parser()

    @staticmethod
    def _file(name, caption=""):
        return type("IndexedFile", (), {
            "file_name": name,
            "caption": caption,
        })()

    def test_active_normalizer_preserves_and_in_movie_title(self):
        normalize = self.active["simplify_search_query"]
        self.assertEqual(
            normalize("Thor Love and Thunder"),
            "thor love and thunder",
        )
        self.assertEqual(
            normalize("War and Peace"),
            "war and peace",
        )

    def test_active_file_parser_preserves_full_display_title(self):
        parsed = self.active["parse_file_entry"](
            self._file("Thor Love and Thunder 2022 1080p Hindi.mkv")
        )
        self.assertEqual(parsed["title"], "Thor Love and Thunder")
        self.assertEqual(parsed["year"], "2022")
        self.assertEqual(parsed["quality"], "1080p")

    def test_group_deep_link_slug_keeps_canonical_conjunction(self):
        parsed = self.active["parse_file_entry"](
            self._file("Thor Love and Thunder 2022 1080p Hindi.mkv")
        )
        payload = "-".join(
            part for part in (parsed["title"], parsed["year"]) if part
        ).replace(" ", "-")
        self.assertEqual(payload, "Thor-Love-and-Thunder-2022")
        self.assertEqual(payload.replace("-", " "), "Thor Love and Thunder 2022")

    def test_release_metadata_noise_is_still_normalized(self):
        normalize = self.active["simplify_search_query"]
        self.assertEqual(
            normalize("Thor Love and Thunder 1080p English"),
            "thor love and thunder",
        )

    def test_file_delivery_respects_auto_delete_setting(self):
        source = (ROOT / "plugins" / "commands.py").read_text(encoding="utf-8")
        tree = ast.parse(source, filename="plugins/commands.py")
        scheduler = next(
            node for node in tree.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "_schedule_file_auto_delete"
        )
        argument_names = {arg.arg for arg in scheduler.args.args}
        self.assertIn("enabled", argument_names)
        self.assertTrue(any(
            isinstance(node, ast.If)
            and isinstance(node.test, ast.UnaryOp)
            and isinstance(node.test.op, ast.Not)
            and isinstance(node.test.operand, ast.Name)
            and node.test.operand.id == "enabled"
            for node in ast.walk(scheduler)
        ))

        delivery_calls = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_schedule_file_auto_delete"
        ]
        self.assertEqual(len(delivery_calls), 3)
        for call in delivery_calls:
            enabled_arg = next(
                (kw.value for kw in call.keywords if kw.arg == "enabled"),
                None,
            )
            self.assertIsNotNone(enabled_arg)
            self.assertIsInstance(enabled_arg, ast.Call)
            self.assertEqual(ast.unparse(enabled_arg), "settings.get('auto_delete', AUTO_DELETE)")



    def test_countdown_worker_reports_real_notice_update_and_has_client_fallback(self):
        source = (ROOT / "database" / "auto_delete.py").read_text(encoding="utf-8")
        tree = ast.parse(source, filename="database/auto_delete.py")
        worker = next(
            node for node in tree.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "run_auto_delete_worker"
        )
        calls = [
            node for node in ast.walk(worker)
            if isinstance(node, ast.Call)
        ]
        call_names = {
            node.func.attr for node in calls
            if isinstance(node.func, ast.Attribute)
        }
        self.assertIn("edit_text", call_names)
        self.assertIn("edit_message_text", call_names)
        self.assertIn("get_messages", call_names)
        worker_text = ast.unparse(worker)
        self.assertIn("AUTO_DELETE_COUNTDOWN_UPDATED", worker_text)
        self.assertIn("AUTO_DELETE_COUNTDOWN_NOTICE_ID_MISSING", worker_text)
        self.assertIn("AUTO_DELETE_COUNTDOWN_NOTICE_NOT_FOUND", worker_text)
        self.assertIn("notice_updated", worker_text)


if __name__ == "__main__":
    unittest.main()
