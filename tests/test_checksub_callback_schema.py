import ast
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ChecksubCallbackSchemaTests(unittest.TestCase):
    def test_active_handler_validates_payload_before_unpacking(self):
        source = (ROOT / "plugins" / "Premium.py").read_text(encoding="utf-8")
        tree = ast.parse(source, filename="plugins/Premium.py")
        matches = []

        for node in ast.walk(tree):
            if not isinstance(node, ast.If):
                continue
            test = ast.unparse(node.test)
            if "query.data.startswith" in test and "checksub" in test:
                matches.append(node)

        self.assertEqual(len(matches), 1, "Expected one active checksub callback branch")
        branch = matches[0]
        handler_try = next(stmt for stmt in branch.body if isinstance(stmt, ast.Try))
        guard_line = next(
            child.lineno for child in ast.walk(handler_try)
            if isinstance(child, ast.If)
            and "len(callback_parts) != 3" in ast.unparse(child.test)
        )
        unpack_line = next(
            child.lineno for child in ast.walk(handler_try)
            if isinstance(child, ast.Assign)
            and any(
                isinstance(target, (ast.Tuple, ast.List))
                and len(target.elts) == 3
                for target in child.targets
            )
        )
        self.assertLess(guard_line, unpack_line)

    def test_stale_callback_gets_user_facing_expired_button_message(self):
        source = (ROOT / "plugins" / "Premium.py").read_text(encoding="utf-8")
        self.assertIn(
            "This button has expired. Please request the file again.", source
        )
        self.assertIn("CHECKSUB_INVALID_CALLBACK_DATA", source)


if __name__ == "__main__":
    unittest.main()
