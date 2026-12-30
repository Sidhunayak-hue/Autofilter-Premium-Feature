import ast
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ForceSubPendingRequestTests(unittest.TestCase):
    # Regression coverage for the unified request-mode flow.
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

    def test_only_currently_pending_telegram_request_satisfies_gate(self):
        source = (ROOT / "utils.py").read_text(encoding="utf-8")
        tree = ast.parse(source, filename="utils.py")
        function = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "is_subscribed"
        )
        body = ast.unparse(function)
        self.assertIn("force_sub_pending_requests", body)
        self.assertIn("get_chat_join_requests", body)
        self.assertIn("FORCE_SUB_PENDING_REQUEST_ACCEPTED", body)
        self.assertIn("FORCE_SUB_PENDING_REQUEST_NOT_FOUND", body)
        self.assertIn("FORCE_SUB_PENDING_REQUEST_CHECK_FAILED", body)
        self.assertIn("return None", body)
        live_check = body.index("get_chat_join_requests")
        accepted = body.index("FORCE_SUB_PENDING_REQUEST_ACCEPTED")
        invite_creation = body.index("create_chat_invite_link")
        self.assertLess(live_check, accepted)
        self.assertLess(accepted, invite_creation)
        pending_branch = body[live_check:invite_creation]
        self.assertIn("requester.id", pending_branch)
        self.assertIn("delete_one", pending_branch)
        self.assertNotIn("expires_at", pending_branch)


    def test_retry_callback_uses_the_same_bot_id_keyed_channel_config(self):
        source = (ROOT / "plugins" / "Premium.py").read_text(encoding="utf-8")
        tree = ast.parse(source, filename="plugins/Premium.py")
        function = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "_get_runtime_force_sub_channels"
        )
        body = ast.unparse(function)
        self.assertIn("{'bot_id': int(bot_id)}", body)
        self.assertNotIn("db.get_bot_setting(", body)
        self.assertIn("db.botcol.find_one", body)
        self.assertIn("FORCE_SUB_RUNTIME_CONFIG", body)

    def test_request_mode_provisions_and_persists_invite_during_setup(self):
        source = (ROOT / "plugins" / "commands.py").read_text(encoding="utf-8")
        tree = ast.parse(source, filename="plugins/commands.py")
        function = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "set_force_sub_link_mode"
        )
        body = ast.unparse(function)
        self.assertIn("create_chat_invite_link", body)
        self.assertIn("creates_join_request=True", body)
        self.assertIn("FORCE_SUB_INVITE_LINKS", body)
        self.assertIn("FORCE_SUB_REQUEST_LINK_SETUP_FAILED", body)

    def test_existing_get_files_retry_routes_remain_connected(self):
        premium = (ROOT / "plugins" / "Premium.py").read_text(encoding="utf-8")
        commands = (ROOT / "plugins" / "commands.py").read_text(encoding="utf-8")
        self.assertIn('query.data == "fsub_pending"', premium)
        self.assertIn("_force_sub_prompt(sub_buttons)", commands)
        self.assertIn("_force_sub_prompt(btn)", commands)


if __name__ == "__main__":
    unittest.main()
