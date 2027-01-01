"""Regression tests for Premium Access membership lookup caching."""
import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "plugins" / "commands.py"


class PremiumMembershipCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = SOURCE.read_text(encoding="utf-8")
        cls.tree = ast.parse(cls.source, filename=str(SOURCE))
        cls.functions = {
            node.name: node
            for node in cls.tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }

    def test_non_members_are_handled_as_expected_not_participant_results(self):
        lookup = ast.unparse(self.functions["_fetch_premium_channel_membership"])
        self.assertIn("except UserNotParticipant", lookup)
        self.assertIn("return (False, True)", lookup)
        self.assertNotIn("logger.warning", lookup.split("except UserNotParticipant:", 1)[1].split("except Exception", 1)[0])

    def test_transient_errors_fail_closed_without_negative_caching(self):
        lookup = ast.unparse(self.functions["_fetch_premium_channel_membership"])
        self.assertIn("except Exception", lookup)
        self.assertIn("return (False, False)", lookup)

    def test_concurrent_checks_share_one_in_flight_lookup(self):
        access = ast.unparse(self.functions["_has_unlimited_file_access"])
        self.assertIn("_PREMIUM_CHANNEL_CHECK_TASKS.get(user_id)", access)
        self.assertIn("asyncio.create_task", access)
        self.assertIn("_PREMIUM_CHANNEL_CHECK_TASKS.pop", access)

    def test_successful_member_and_non_member_results_use_short_cache(self):
        access = ast.unparse(self.functions["_has_unlimited_file_access"])
        self.assertIn("if cache_result:", access)
        self.assertIn("_PREMIUM_CHANNEL_CACHE[user_id]", access)
        self.assertIn("_PREMIUM_CHANNEL_CACHE_TTL", access)


if __name__ == "__main__":
    unittest.main()
