import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import health_guard as hg
import preferences
import read_offload_guard as rg
import switch_mode as sm


class GuardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = self.root / "transcript.jsonl"
        self.health = self.root / "health.json"
        self.options = {"healthEnabled": True, "offloadEnabled": True, "delegateModel": ""}
        self.mode = {"mode": "efficient"}
        for replacement in (
            patch.multiple(hg, HEALTH_STATE_FILE=self.health, HEALTH_LOCK_FILE=self.root / ".lock"),
            patch.multiple(rg, READ_GUARD_STATE_FILE=self.root / "read.json",
                           READ_GUARD_LOCK_FILE=self.root / ".read-lock"),
            patch.object(sm, "DATA_DIR", self.root), patch.object(sm, "load_state", return_value=self.mode),
            patch.object(preferences, "load", return_value=self.options),
        ):
            replacement.start()
            self.addCleanup(replacement.stop)
        self.event = {"conversationId": "conv1", "transcriptPath": str(self.log)}
        self.user_turn()

    def append_row(self, **row):
        with self.log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row) + "\n")

    def user_turn(self, content="review files"):
        self.append_row(type="USER_INPUT", source="USER_EXPLICIT", content=content)

    def usage(self, count):
        self.append_row(type="PLANNER_RESPONSE", usage={"input_tokens": count - 1000, "cache_read_tokens": 1000})

    def read(self, name, content=b"", **args):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return rg.evaluate_read_tool({**self.event, "toolCall": {"name": "read_file",
                                      "args": {"Path": str(target), **args}}})

    def test_watermarks_rearm_and_notify_once(self):
        self.usage(164999)
        self.assertEqual(hg.evaluate_pre_invocation(self.event), [])
        self.assertFalse(self.health.exists())
        self.usage(165000)
        self.assertEqual(hg.evaluate_pre_invocation(self.event)[0]["systemMessage"]["systemMessage"], "")
        self.assertEqual(hg.evaluate_pre_invocation(self.event), [])
        self.usage(240000)
        self.assertTrue(hg.evaluate_pre_invocation(self.event)[0]["systemMessage"]["systemMessage"])
        self.usage(119999)
        self.assertEqual(hg.evaluate_pre_invocation(self.event), [])
        self.usage(165000)
        self.assertEqual(len(hg.evaluate_pre_invocation(self.event)), 1)

    def test_failures_one_shot_and_privacy(self):
        failure = {**self.event, "terminationReason": "ERROR", "error": "timeout PRIVATE-test-marker"}
        hg.record_stop_event(failure)
        self.assertNotIn("PRIVATE", json.dumps(hg.evaluate_pre_invocation(self.event)))
        self.assertEqual(hg.evaluate_pre_invocation(self.event), [])
        hg.record_stop_event(failure)
        self.assertIn("连续发生 2 次", str(hg.evaluate_pre_invocation(self.event)))
        self.assertNotIn("PRIVATE", self.health.read_text("utf-8"))
        hg.record_stop_event({**self.event, "terminationReason": "NO_TOOL_CALL"})
        hg.record_stop_event(failure)
        self.assertNotIn("连续", str(hg.evaluate_pre_invocation(self.event)))

    def test_read_exemptions_and_delegation(self):
        data = b"x" * 30001
        self.options["delegateModel"] = "sample-model"
        for mode in ("efficient", "lite"):
            self.mode["mode"] = mode
            denied = self.read("large.txt", data)
            self.assertEqual(denied["decision"], "deny")
            self.assertIn("sample-model", denied["reason"])
            self.assertEqual(self.read("large.txt", data, StartLine=1, EndLine=300)["decision"], "allow")
            self.assertEqual(self.read("small.txt", b"x")["decision"], "allow")
        self.mode["mode"] = "normal"
        self.assertEqual(self.read("large.txt", data)["decision"], "allow")
        self.mode["mode"] = "efficient"
        self.event["lastUserInput"] = "请直接读取"
        self.assertEqual(self.read("large.txt", data)["decision"], "allow")
        del self.event["lastUserInput"]
        self.user_turn("请直接读取")
        self.assertEqual(self.read("large.txt", data)["decision"], "allow")

    def test_batching_by_unique_file_and_turn(self):
        data = b"x" * 15000
        for file, decision in (("a", "allow"), ("a", "allow"), ("b", "allow"), ("c", "deny")):
            self.assertEqual(self.read(file, data)["decision"], decision)
        self.assertEqual(self.read("a.png")["decision"], "allow")
        self.assertEqual(self.read("b.pdf")["decision"], "deny")
        self.user_turn()
        self.assertEqual(self.read("b.pdf")["decision"], "allow")
        self.usage(120000)
        self.assertEqual(self.read("single.jpg")["decision"], "deny")
        self.assertEqual(self.read(".user_uploaded/screenshot.jpg")["decision"], "allow")

    def test_unknown_or_subagent_allowed_even_with_matching_quoted_text(self):
        self.log.unlink()
        self.assertEqual(self.read("big", b"z" * 31000)["decision"], "allow")
        self.append_row(type="USER_INPUT", source="SUBAGENT", content="USER_EXPLICIT")
        self.user_turn()
        self.assertEqual(self.read("big", b"z" * 31000)["decision"], "allow")

    def test_disabled_guards(self):
        self.options.update(healthEnabled=False, offloadEnabled=False)
        self.usage(250000)
        hg.record_stop_event({**self.event, "terminationReason": "ERROR"})
        self.assertEqual(hg.evaluate_pre_invocation(self.event), [])
        self.assertFalse(self.health.exists())
        self.assertEqual(self.read("big", b"z" * 31000)["decision"], "allow")
