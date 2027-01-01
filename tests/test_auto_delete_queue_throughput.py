"""Regression checks for the persistent auto-delete queue worker."""
import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "database" / "auto_delete.py"


class AutoDeleteQueueThroughputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = SOURCE.read_text(encoding="utf-8")
        cls.tree = ast.parse(cls.source, filename=str(SOURCE))
        cls.functions = {
            node.name: node
            for node in cls.tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }

    def test_completion_notice_cleanup_is_scheduled_outside_queue_worker(self):
        worker = self.functions["run_auto_delete_worker"]
        worker_text = ast.unparse(worker)
        self.assertIn("_schedule_notice_cleanup", worker_text)
        self.assertLess(
            worker_text.index("_schedule_notice_cleanup"),
            worker_text.index("collection.delete_one"),
        )

        notice_branch = next(
            node for node in ast.walk(worker)
            if isinstance(node, ast.If)
            and isinstance(node.test, ast.Name)
            and node.test.id == "notice_id"
        )
        notice_branch_text = ast.unparse(notice_branch)
        self.assertNotIn("await asyncio.sleep(5)", notice_branch_text)
        self.assertNotIn("await notice.delete()", notice_branch_text)

    def test_notice_cleanup_retains_five_second_display_without_blocking_worker(self):
        cleanup = self.functions["_delete_notice_after_delay"]
        cleanup_text = ast.unparse(cleanup)
        self.assertIn("await asyncio.sleep(5)", cleanup_text)
        self.assertIn("client.delete_messages", cleanup_text)

        scheduler = self.functions["_schedule_notice_cleanup"]
        scheduler_text = ast.unparse(scheduler)
        self.assertIn("asyncio.create_task", scheduler_text)
        self.assertIn("_NOTICE_CLEANUP_TASKS.add", scheduler_text)
        self.assertIn("task.add_done_callback", scheduler_text)

    def test_unchanged_telegram_notices_are_treated_as_success(self):
        worker_text = ast.unparse(self.functions["run_auto_delete_worker"])
        self.assertGreaterEqual(worker_text.count("MessageNotModified"), 3)
        imports = [
            node.module
            for node in self.tree.body
            if isinstance(node, ast.ImportFrom)
        ]
        self.assertIn("pyrogram.errors", imports)


    def test_countdown_update_and_delete_retry_paths_remain_present(self):
        worker_text = ast.unparse(self.functions["run_auto_delete_worker"])
        self.assertIn("next_update_at", worker_text)
        self.assertIn("AUTO_DELETE_COUNTDOWN_UPDATED", worker_text)
        self.assertIn("AUTO_DELETE_COUNTDOWN_UPDATE_FAILED", worker_text)
        self.assertIn("_delete_ids_strict", worker_text)
        self.assertIn("AUTO_DELETE_PARTIAL", worker_text)
        self.assertIn("AUTO_DELETE_COMPLETED", worker_text)


if __name__ == "__main__":
    unittest.main()
