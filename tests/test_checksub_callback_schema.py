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
            if 'query.data.startswith("checksub")' in test:
                matches.append(node)

        self.assertEqual(len(matches), 1, "Expected one active checksub callback branch")
        branch = matches[0]
        statements = branch.body
        guard_index = next(
            i for i, stmt in enumerate(statements)
            if isinstance(stmt, ast.Try)
            and any(
                isinstance(child, ast.If)
                and "len(callback_parts) != 3" in ast.unparse(child.test)
                for child in ast.walk(stmt)
            )
        )
        unpack_index = next(
            i for i, stmt in enumerate(statements)
            if isinstance(stmt, ast.Try)
            and any(
                isinstance(child, ast.Assign)
                and any(
                    isinstance(target, (ast.Tuple, ast.List))
                    and len(target.elts) == 3
                    for target in child.targets
                )
                for child in ast.walk(stmt)
            )
        )
        self.assertLess(guard_index, unpack_index)

    def test_stale_callback_gets_user_facing_expired_button_message(self):
        source = (ROOT / "plugins" / "Premium.py").read_text(encoding="utf-8")
        self.assertIn(
            "This button has expired. Please request the file again.", source
        )
        self.assertIn("CHECKSUB_INVALID_CALLBACK_DATA", source)


if __name__ == "__main__":
    unittest.main()
