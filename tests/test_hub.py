"""Integration tests: run the hub on an ephemeral port, speak real A2A."""

import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from a2a_comm import hub, paths, protocol, store


class HubTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls._old_home = os.environ.get(paths.ENV_HOME)
        os.environ[paths.ENV_HOME] = cls._tmp.name
        paths.ensure_dirs()
        cls.server = hub.create_server(port=0)
        cls.port = cls.server.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        if cls._old_home is None:
            os.environ.pop(paths.ENV_HOME, None)
        else:
            os.environ[paths.ENV_HOME] = cls._old_home
        cls._tmp.cleanup()

    def _http(self, method, path, payload=None, expect_status=200):
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, expect_status)
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as err:
            self.assertEqual(err.code, expect_status)
            return json.loads(err.read().decode())

    def _rpc(self, agent, method, params, request_id=1):
        return self._http(
            "POST",
            f"/agents/{agent}",
            {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
        )


class EndToEndTests(HubTestCase):
    def test_01_health(self):
        result = self._http("GET", "/health")
        self.assertTrue(result["ok"])

    def test_02_register_and_discover(self):
        result = self._http("POST", "/registry",
                            {"name": "alice", "description": "frontend session"})
        self.assertTrue(result["ok"])
        self._http("POST", "/registry", {"name": "bob", "description": "backend session"})

        registry = self._http("GET", "/registry")
        self.assertEqual([a["name"] for a in registry["agents"]], ["alice", "bob"])

        card = self._http("GET", "/agents/alice/.well-known/agent-card.json")
        self.assertEqual(card["name"], "alice")
        self.assertEqual(card["protocolVersion"], protocol.PROTOCOL_VERSION)
        self.assertTrue(card["url"].endswith("/agents/alice"))

    def test_03_register_rejects_bad_names(self):
        result = self._http("POST", "/registry", {"name": "../evil"}, expect_status=400)
        self.assertIn("error", result)
        result = self._http("POST", "/registry", {"nope": 1}, expect_status=400)
        self.assertIn("error", result)

    def test_04_message_send_delivers_to_inbox(self):
        self._http("POST", "/registry", {"name": "alice", "description": ""})
        message = protocol.make_message("hello from bob", "bob")

        response = self._rpc("alice", "message/send", {"message": message})

        task = response["result"]
        self.assertEqual(task["kind"], "task")
        self.assertEqual(task["status"]["state"], "completed")

        inbox = store.read_inbox("alice")
        self.assertEqual(inbox[-1]["text"], "hello from bob")
        self.assertEqual(inbox[-1]["from"], "bob")
        self.assertEqual(inbox[-1]["taskId"], task["id"])

    def test_05_tasks_get_roundtrip(self):
        self._http("POST", "/registry", {"name": "alice", "description": ""})
        message = protocol.make_message("task lookup test", "bob")
        sent = self._rpc("alice", "message/send", {"message": message})["result"]

        fetched = self._rpc("alice", "tasks/get", {"id": sent["id"]})["result"]
        self.assertEqual(fetched["id"], sent["id"])

        missing = self._rpc("alice", "tasks/get", {"id": "0" * 32})
        self.assertEqual(missing["error"]["code"], protocol.A2A_TASK_NOT_FOUND)

    def test_06_send_to_unregistered_agent_fails(self):
        message = protocol.make_message("hi", "bob")
        response = self._rpc("ghost", "message/send", {"message": message})
        self.assertEqual(response["error"]["code"], protocol.JSONRPC_INVALID_REQUEST)

    def test_07_unknown_method_and_unsupported_stream(self):
        self._http("POST", "/registry", {"name": "alice", "description": ""})
        response = self._rpc("alice", "bogus/method", {})
        self.assertEqual(response["error"]["code"], protocol.JSONRPC_METHOD_NOT_FOUND)

        response = self._rpc("alice", "message/stream", {})
        self.assertEqual(response["error"]["code"], protocol.A2A_UNSUPPORTED_OPERATION)

    def test_08_invalid_params(self):
        self._http("POST", "/registry", {"name": "alice", "description": ""})
        response = self._rpc("alice", "message/send", {"message": {"parts": []}})
        self.assertEqual(response["error"]["code"], protocol.JSONRPC_INVALID_PARAMS)

    def test_09_unregister(self):
        self._http("POST", "/registry", {"name": "temp-agent", "description": ""})
        result = self._http("DELETE", "/registry/temp-agent")
        self.assertTrue(result["ok"])
        self._http("DELETE", "/registry/temp-agent", expect_status=404)
        self._http("GET", "/agents/temp-agent/.well-known/agent-card.json",
                   expect_status=404)

    def test_10_unknown_routes_404(self):
        self._http("GET", "/nope", expect_status=404)
        self._http("POST", "/nope", payload={}, expect_status=404)
        self._http("DELETE", "/nope", expect_status=404)

    def test_11_inbox_endpoint_with_after_cursor(self):
        self._http("POST", "/registry", {"name": "carol", "description": ""})
        for text in ("first", "second"):
            self._rpc("carol", "message/send",
                      {"message": protocol.make_message(text, "bob")})

        full = self._http("GET", "/agents/carol/inbox")
        self.assertEqual(full["total"], 2)
        self.assertEqual([m["text"] for m in full["messages"]], ["first", "second"])

        tail = self._http("GET", "/agents/carol/inbox?after=1")
        self.assertEqual(tail["total"], 2)
        self.assertEqual([m["text"] for m in tail["messages"]], ["second"])

        self._http("GET", "/agents/ghost/inbox", expect_status=404)

    def test_11b_inbox_longpoll_returns_on_arrival(self):
        self._http("POST", "/registry", {"name": "dave", "description": ""})

        def send_later():
            time.sleep(1.0)
            self._rpc("dave", "message/send",
                      {"message": protocol.make_message("late arrival", "bob")})

        threading.Thread(target=send_later, daemon=True).start()
        start = time.monotonic()
        result = self._http("GET", "/agents/dave/inbox?after=0&wait=10")
        elapsed = time.monotonic() - start

        self.assertEqual([m["text"] for m in result["messages"]], ["late arrival"])
        self.assertLess(elapsed, 8, "long-poll should return on arrival, not timeout")
        self.assertGreaterEqual(elapsed, 0.9, "should have blocked until the send")

    def test_11c_inbox_longpoll_times_out_empty(self):
        self._http("POST", "/registry", {"name": "erin", "description": ""})
        start = time.monotonic()
        result = self._http("GET", "/agents/erin/inbox?after=0&wait=1")
        elapsed = time.monotonic() - start

        self.assertEqual(result["messages"], [])
        self.assertGreaterEqual(elapsed, 0.9)

    def test_12_bearer_token_auth(self):
        self._http("POST", "/registry", {"name": "alice", "description": ""})
        os.environ[paths.ENV_TOKEN] = "s3cret"
        try:
            # no token -> 401 (health stays open)
            self._http("GET", "/registry", expect_status=401)
            self._http("POST", "/registry", {"name": "x"}, expect_status=401)
            self._http("DELETE", "/registry/alice", expect_status=401)
            self._http("GET", "/health")

            # correct token -> allowed
            req = urllib.request.Request(self.base + "/registry")
            req.add_header("Authorization", "Bearer s3cret")
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
        finally:
            os.environ.pop(paths.ENV_TOKEN, None)


if __name__ == "__main__":
    unittest.main()
