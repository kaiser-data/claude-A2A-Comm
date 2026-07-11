"""Unit tests for a2a_comm.store using an isolated A2A_COMM_HOME."""

import os
import tempfile
import threading
import time
import unittest

from a2a_comm import paths, store


class StoreTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get(paths.ENV_HOME)
        os.environ[paths.ENV_HOME] = self._tmp.name
        paths.ensure_dirs()

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop(paths.ENV_HOME, None)
        else:
            os.environ[paths.ENV_HOME] = self._old_home
        self._tmp.cleanup()


class NameValidationTests(StoreTestCase):
    def test_valid_names(self):
        for name in ("alice", "bob-2", "front_end", "A1"):
            self.assertTrue(store.is_valid_agent_name(name), name)

    def test_invalid_names(self):
        for name in ("", "a b", "x/y", "../etc", "a" * 65, "dot.name"):
            self.assertFalse(store.is_valid_agent_name(name), name)


class RegistryTests(StoreTestCase):
    def test_register_list_get_unregister(self):
        store.register_agent("alice", "frontend")
        store.register_agent("bob", "backend")

        names = [a["name"] for a in store.list_agents()]
        self.assertEqual(names, ["alice", "bob"])
        self.assertEqual(store.get_agent("alice")["description"], "frontend")
        self.assertIn("registered_at", store.get_agent("alice"))

        self.assertTrue(store.unregister_agent("alice"))
        self.assertIsNone(store.get_agent("alice"))
        self.assertFalse(store.unregister_agent("alice"))

    def test_reregister_overwrites(self):
        store.register_agent("alice", "old")
        store.register_agent("alice", "new")

        self.assertEqual(store.get_agent("alice")["description"], "new")
        self.assertEqual(len(store.list_agents()), 1)

    def test_concurrent_registrations_lose_nothing(self):
        names = [f"agent-{i}" for i in range(20)]
        threads = [
            threading.Thread(target=store.register_agent, args=(n, ""))
            for n in names
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        registered = {a["name"] for a in store.list_agents()}
        self.assertEqual(registered, set(names))


class InboxTests(StoreTestCase):
    def _msg(self, n):
        return {"id": f"m{n}", "ts": "2026-01-01T00:00:00+00:00",
                "from": "bob", "to": "alice", "text": f"msg {n}"}

    def test_append_and_read(self):
        store.append_inbox("alice", self._msg(1))
        store.append_inbox("alice", self._msg(2))

        inbox = store.read_inbox("alice")
        self.assertEqual([m["text"] for m in inbox], ["msg 1", "msg 2"])

    def test_read_missing_inbox_is_empty(self):
        self.assertEqual(store.read_inbox("nobody"), [])

    def test_cursor_and_unread(self):
        store.append_inbox("alice", self._msg(1))
        store.append_inbox("alice", self._msg(2))

        self.assertEqual(len(store.unread_messages("alice")), 2)
        store.set_cursor("alice", 2)
        self.assertEqual(store.unread_messages("alice"), [])

        store.append_inbox("alice", self._msg(3))
        unread = store.unread_messages("alice")
        self.assertEqual([m["text"] for m in unread], ["msg 3"])

    def test_corrupt_lines_are_skipped(self):
        store.append_inbox("alice", self._msg(1))
        with open(paths.inbox_file("alice"), "a", encoding="utf-8") as fh:
            fh.write("not json\n")
        store.append_inbox("alice", self._msg(2))

        self.assertEqual(len(store.read_inbox("alice")), 2)


class TaskStoreTests(StoreTestCase):
    def test_save_and_load_task(self):
        task = {"id": "0f8fad5b-d9cb-469f-a165-70867728950e", "kind": "task"}
        store.save_task(task)

        self.assertEqual(store.load_task(task["id"]), task)

    def test_load_rejects_traversal_ids(self):
        self.assertIsNone(store.load_task("../../etc/passwd"))
        self.assertIsNone(store.load_task("no such"))

    def test_prune_removes_only_old_tasks(self):
        old_task = {"id": "0f8fad5b-d9cb-469f-a165-708677289501", "kind": "task"}
        new_task = {"id": "0f8fad5b-d9cb-469f-a165-708677289502", "kind": "task"}
        store.save_task(old_task)
        store.save_task(new_task)
        two_days_ago = time.time() - 2 * 86400
        os.utime(paths.task_file(old_task["id"]), (two_days_ago, two_days_ago))

        removed = store.prune_tasks(older_than_days=1)

        self.assertEqual(removed, 1)
        self.assertIsNone(store.load_task(old_task["id"]))
        self.assertEqual(store.load_task(new_task["id"]), new_task)

    def test_prune_on_empty_dir_is_zero(self):
        self.assertEqual(store.prune_tasks(older_than_days=1), 0)


class HubInfoTests(StoreTestCase):
    def test_hub_info_roundtrip(self):
        self.assertIsNone(store.load_hub_info())
        store.save_hub_info({"port": 1234, "pid": 42, "started": "x"})
        self.assertEqual(store.load_hub_info()["port"], 1234)
        store.clear_hub_info()
        self.assertIsNone(store.load_hub_info())
        store.clear_hub_info()  # idempotent


if __name__ == "__main__":
    unittest.main()
