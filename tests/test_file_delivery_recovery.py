import ast
import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace
import unittest


ROOT = Path(__file__).resolve().parents[1]
COMMANDS = ROOT / "plugins" / "commands.py"


def _function_node(source, name):
    tree = ast.parse(source, filename=str(COMMANDS))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"{name} not found")


def _load_send_helper(get_file_details, *, multiple_db=False, media2=None):
    source = COMMANDS.read_text(encoding="utf-8")
    node = _function_node(source, "_send_indexed_media")
    module = ast.Module(body=[node], type_ignores=[])
    namespace = {
        "get_file_details": get_file_details,
        "logger": logging.getLogger("delivery-test"),
        "MULTIPLE_DB": multiple_db,
        "Media2": media2,
    }
    exec(compile(module, str(COMMANDS), "exec"), namespace)
    return namespace["_send_indexed_media"]


class FakeClient:
    def __init__(self, cached_error=None):
        self.cached_error = cached_error
        self.cached_calls = []
        self.copy_calls = []

    async def send_cached_media(self, **kwargs):
        self.cached_calls.append(kwargs)
        if self.cached_error:
            raise self.cached_error
        return "cached-message"

    async def copy_message(self, **kwargs):
        self.copy_calls.append(kwargs)
        return "copied-message"


class FakeQuery:
    def __init__(self, records):
        self.records = records

    async def to_list(self, length=1):
        return self.records[:length]


class FakeMediaModel:
    def __init__(self, records):
        self.records = records
        self.queries = []

    def find(self, query):
        self.queries.append(query)
        return FakeQuery(self.records)


class FileDeliveryRecoveryTests(unittest.TestCase):
    def test_cached_send_success_does_not_trigger_source_lookup(self):
        lookups = []

        async def lookup(file_id):
            lookups.append(file_id)
            return []

        client = FakeClient()
        send = _load_send_helper(lookup)
        result = asyncio.run(send(client, 123, "file-a", None))

        self.assertEqual(result, "cached-message")
        self.assertEqual(client.copy_calls, [])
        self.assertEqual(lookups, [])

    def test_cached_failure_copies_indexed_source_message(self):
        async def lookup(_file_id):
            return []

        client = FakeClient(RuntimeError("MEDIA_EMPTY"))
        record = SimpleNamespace(source_chat_id=-100123, source_message_id=456)
        send = _load_send_helper(lookup)
        result = asyncio.run(send(
            client, 123, "file-a", record, caption="File",
            protect_content=True, reply_markup="markup",
        ))

        self.assertEqual(result, "copied-message")
        self.assertEqual(client.copy_calls, [{
            "chat_id": 123,
            "from_chat_id": -100123,
            "message_id": 456,
            "caption": "File",
            "protect_content": True,
            "reply_markup": "markup",
        }])

    def test_cached_failure_refreshes_missing_source_metadata(self):
        async def lookup(file_id):
            self.assertEqual(file_id, "file-a")
            return [SimpleNamespace(source_chat_id=-100456, source_message_id=789)]

        client = FakeClient(RuntimeError("MEDIA_EMPTY"))
        send = _load_send_helper(lookup)
        result = asyncio.run(send(client, 123, "file-a", None))

        self.assertEqual(result, "copied-message")
        self.assertEqual(client.copy_calls[0]["from_chat_id"], -100456)
        self.assertEqual(client.copy_calls[0]["message_id"], 789)

    def test_cached_failure_checks_secondary_db_for_source_metadata(self):
        async def lookup(_file_id):
            return [SimpleNamespace(source_chat_id=None, source_message_id=None)]

        secondary = FakeMediaModel([
            SimpleNamespace(source_chat_id=-100789, source_message_id=987)
        ])
        client = FakeClient(RuntimeError("MEDIA_EMPTY"))
        send = _load_send_helper(lookup, multiple_db=True, media2=secondary)
        result = asyncio.run(send(client, 123, "file-a", None))

        self.assertEqual(result, "copied-message")
        self.assertEqual(secondary.queries, [{"file_id": "file-a"}])
        self.assertEqual(client.copy_calls[0]["from_chat_id"], -100789)
        self.assertEqual(client.copy_calls[0]["message_id"], 987)

    def test_cached_failure_without_any_source_reference_preserves_original_error(self):
        async def lookup(_file_id):
            return [SimpleNamespace(source_chat_id=None, source_message_id=None)]

        client = FakeClient(RuntimeError("MEDIA_EMPTY"))
        send = _load_send_helper(lookup)
        with self.assertRaisesRegex(RuntimeError, "MEDIA_EMPTY"):
            asyncio.run(send(client, 123, "file-a", None))
        self.assertEqual(client.copy_calls, [])

    def test_active_single_file_deep_link_reloads_decoded_record_and_uses_shared_helper(self):
        source = COMMANDS.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(COMMANDS))
        handler = next(
            node for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and "Could not decode fallback file identifier" in ast.get_source_segment(source, node)
        )
        handler_source = ast.get_source_segment(source, handler)
        self.assertIn("decoded_records = await get_file_details(file_id)", handler_source)
        self.assertIn("await _send_indexed_media(", handler_source)
        self.assertNotIn("await client.send_cached_media(", handler_source)

    def test_active_allfiles_batch_continues_using_shared_delivery_helper(self):
        source = COMMANDS.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(COMMANDS))
        handler = next(
            node for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and "Failed to deliver one file in allfiles batch" in ast.get_source_segment(source, node)
        )
        handler_source = ast.get_source_segment(source, handler)
        self.assertIn("await _send_indexed_media(", handler_source)


if __name__ == "__main__":
    unittest.main()
