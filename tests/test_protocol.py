"""Unit tests for a2a_comm.protocol."""

import unittest

from a2a_comm import protocol


class AgentCardTests(unittest.TestCase):
    def test_card_has_required_a2a_fields(self):
        card = protocol.make_agent_card("alice", "frontend work", "http://127.0.0.1:8765")

        self.assertEqual(card["protocolVersion"], protocol.PROTOCOL_VERSION)
        self.assertEqual(card["name"], "alice")
        self.assertEqual(card["url"], "http://127.0.0.1:8765/agents/alice")
        self.assertEqual(card["preferredTransport"], "JSONRPC")
        self.assertIn("capabilities", card)
        self.assertFalse(card["capabilities"]["streaming"])
        self.assertTrue(card["skills"])

    def test_card_default_description_when_empty(self):
        card = protocol.make_agent_card("bob", "", "http://x")

        self.assertIn("bob", card["description"])


class MessageTests(unittest.TestCase):
    def test_make_message_carries_text_and_sender(self):
        msg = protocol.make_message("hello", "alice")

        self.assertEqual(msg["kind"], "message")
        self.assertEqual(protocol.extract_text(msg), "hello")
        self.assertEqual(msg["metadata"]["from"], "alice")
        self.assertTrue(msg["messageId"])

    def test_extract_text_joins_multiple_parts_and_skips_non_text(self):
        msg = {
            "parts": [
                {"kind": "text", "text": "a"},
                {"kind": "file", "uri": "x"},
                {"kind": "text", "text": "b"},
            ]
        }

        self.assertEqual(protocol.extract_text(msg), "a\nb")


class TaskTests(unittest.TestCase):
    def test_make_task_is_completed_and_references_message(self):
        msg = protocol.make_message("hi", "alice")

        task = protocol.make_task("bob", msg, "delivered to bob")

        self.assertEqual(task["kind"], "task")
        self.assertEqual(task["status"]["state"], "completed")
        self.assertEqual(task["history"], [msg])
        self.assertEqual(task["metadata"]["recipient"], "bob")


class JsonRpcTests(unittest.TestCase):
    def test_parse_valid_request(self):
        req_id, method, params = protocol.parse_jsonrpc_request(
            {"jsonrpc": "2.0", "id": 1, "method": "message/send", "params": {"a": 1}}
        )

        self.assertEqual((req_id, method, params), (1, "message/send", {"a": 1}))

    def test_parse_rejects_wrong_version(self):
        with self.assertRaises(protocol.ProtocolError) as ctx:
            protocol.parse_jsonrpc_request({"jsonrpc": "1.0", "method": "x"})
        self.assertEqual(ctx.exception.code, protocol.JSONRPC_INVALID_REQUEST)

    def test_parse_rejects_missing_method(self):
        with self.assertRaises(protocol.ProtocolError):
            protocol.parse_jsonrpc_request({"jsonrpc": "2.0", "id": 1})

    def test_parse_send_params_requires_message_with_text(self):
        with self.assertRaises(protocol.ProtocolError):
            protocol.parse_send_params({})
        with self.assertRaises(protocol.ProtocolError):
            protocol.parse_send_params({"message": {"parts": []}})

        msg = protocol.make_message("ok", "a")
        self.assertEqual(protocol.parse_send_params({"message": msg}), msg)

    def test_result_and_error_envelopes(self):
        self.assertEqual(
            protocol.jsonrpc_result(7, {"x": 1}),
            {"jsonrpc": "2.0", "id": 7, "result": {"x": 1}},
        )
        err = protocol.jsonrpc_error(7, -32601, "nope")
        self.assertEqual(err["error"], {"code": -32601, "message": "nope"})


if __name__ == "__main__":
    unittest.main()
