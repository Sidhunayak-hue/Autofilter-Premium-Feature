import ast
import asyncio
import logging
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


def _function(tree, name):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"{name} not found")


def _load_poster_resolver(timeout=0.02):
    source = (ROOT / "plugins" / "Premium.py").read_text(encoding="utf-8")
    tree = ast.parse(source, filename="plugins/Premium.py")
    function = _function(tree, "_resolve_poster_for_result")
    module = ast.Module(body=[function], type_ignores=[])
    namespace = {
        "asyncio": asyncio,
        "logger": logging.getLogger("test.poster_delivery"),
        "POSTER_LOOKUP_TIMEOUT_SECONDS": timeout,
        "get_search_poster_url": None,
    }
    exec(compile(ast.fix_missing_locations(module), "plugins/Premium.py", "exec"), namespace)
    return namespace["_resolve_poster_for_result"], namespace


class SearchResultPosterDeadlineTests(unittest.IsolatedAsyncioTestCase):
    async def test_completed_poster_is_returned(self):
        resolve, _ = _load_poster_resolver()
        expected = {"source": "url", "url": "https://example.invalid/poster.jpg"}

        async def lookup():
            return expected

        task = asyncio.create_task(lookup())
        self.assertEqual(
            await resolve("Star Trek Beyond 2016", poster_task=task),
            expected,
        )

    async def test_stalled_poster_lookup_times_out_and_is_cancelled(self):
        resolve, _ = _load_poster_resolver(timeout=0.01)
        never = asyncio.Event()

        async def lookup():
            await never.wait()

        task = asyncio.create_task(lookup())
        result = await resolve("Star Trek Beyond 2016", poster_task=task)

        self.assertIsNone(result)
        self.assertTrue(task.cancelled())

    async def test_poster_lookup_exception_does_not_escape_delivery_helper(self):
        resolve, _ = _load_poster_resolver()

        async def lookup():
            raise RuntimeError("poster database unavailable")

        task = asyncio.create_task(lookup())
        self.assertIsNone(
            await resolve("Star Trek Beyond 2016", poster_task=task)
        )

    async def test_resolver_creates_lookup_when_no_task_is_supplied(self):
        resolve, namespace = _load_poster_resolver()
        expected = {"source": "telegram", "file_id": "poster-file-id"}
        calls = []

        async def lookup(query):
            calls.append(query)
            return expected

        namespace["get_search_poster_url"] = lookup
        self.assertEqual(await resolve("Example Movie"), expected)
        self.assertEqual(calls, ["Example Movie"])

    def test_active_sender_uses_bounded_resolver_and_keeps_text_fallback(self):
        source = (ROOT / "plugins" / "Premium.py").read_text(encoding="utf-8")
        tree = ast.parse(source, filename="plugins/Premium.py")
        sender = _function(tree, "send_result_message")
        calls = [
            node for node in ast.walk(sender)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_resolve_poster_for_result"
        ]
        self.assertEqual(len(calls), 1)
        self.assertTrue(any(
            isinstance(node, ast.Attribute) and node.attr == "reply_text"
            for node in ast.walk(sender)
        ))


if __name__ == "__main__":
    unittest.main()
