import ast
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ForceSubPendingRequestTests(unittest.TestCase):
    def test_join_request_listener_tracks_dynamic_request_mode_channels(self):
        source = (ROOT / "plugins" / "join_req.py").read_text(encoding="utf-8")
        tree = ast.parse(source, filename="plugins/join_req.py")
        handlers = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "join_reqs"
        ]
        self.assertEqual(len(handlers), 1)
        handler = handlers[0]
        decorator = ast.unparse(handler.decorator_list[0])
        self.assertEqual(decorator, "Client.on_chat_join_request()")
        body = ast.unparse(handler)
        self.assertIn("AUTH_CHANNELS", body)
        self.assertIn("FORCE_SUB_LINK_MODES", body)
        self.assertIn("force_sub_pending_requests", body)
        self.assertIn("FORCE_SUB_JOIN_REQUEST_RECEIVED", body)

    def test_pending_request_satisfies_gate_without_waiting_for_approval(self):
        source = (ROOT / "utils.py").read_text(encoding="utf-8")
        tree = ast.parse(source, filename="utils.py")
        function = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "is_subscribed"
        )
        body = ast.unparse(function)
        self.assertIn("force_sub_pending_requests", body)
        self.assertIn("expires_at", body)
        self.assertIn("FORCE_SUB_PENDING_REQUEST_ACCEPTED", body)
        self.assertIn("return None", body)
        pending_check = body.index("FORCE_SUB_PENDING_REQUEST_ACCEPTED")
        invite_creation = body.index("create_chat_invite_link")
        self.assertLess(pending_check, invite_creation)
        pending_branch = body[pending_check:invite_creation]
        self.assertIn("return None", pending_branch)
        self.assertNotIn("Request Pending", pending_branch)

    def test_existing_get_files_retry_routes_remain_connected(self):
        premium = (ROOT / "plugins" / "Premium.py").read_text(encoding="utf-8")
        commands = (ROOT / "plugins" / "commands.py").read_text(encoding="utf-8")
        self.assertIn('query.data == "fsub_pending"', premium)
        self.assertIn("_force_sub_prompt(sub_buttons)", commands)
        self.assertIn("_force_sub_prompt(btn)", commands)


if __name__ == "__main__":
    unittest.main()
