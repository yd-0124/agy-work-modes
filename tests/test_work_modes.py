import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import switch_mode as sm


class WorkModesTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="agy-work-modes-")
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.profile = self.home / ".gemini/config"
        self.data = self.home / ".gemini/antigravity/plugin_data/agy-work-modes"
        self.config = self.profile / "config.json"
        self.state = self.data / "mode_state.json"
        self.initial = {"plugins": {"sample-one": {"enabled": True}, "sample-two": {"enabled": False},
                                    "sample-three": {"metadata": "keep"}},
                        "userSettings": {"marker": "unchanged"}}
        for name in self.initial["plugins"]:
            folder = self.profile / "plugins" / name
            folder.mkdir(parents=True)
            (folder / "plugin.json").write_text(json.dumps({"name": name}), encoding="utf-8")
        self.config.write_text(json.dumps(self.initial), encoding="utf-8")
        paths = patch.multiple(
            sm, CONFIG_FILE=self.config, STATE_FILE=self.state,
            PENDING_SYNC_FILE=self.data / ".plugin-sync.json",
            LITE_PLUGINS_FILE=self.data / "lite_plugins.json",
        )
        paths.start()
        self.addCleanup(paths.stop)
        # Pin the default lock of the imported module to the fixture directory.
        lock = sm.file_lock
        fixture_lock = patch.object(sm, "file_lock", lambda *args, **kwargs: lock(
            self.data / ".mode_lock", timeout=kwargs.get("timeout", 5.0)))
        fixture_lock.start()
        self.addCleanup(fixture_lock.stop)
        self.env = os.environ.copy()
        self.env.update(USERPROFILE=str(self.home), HOME=str(self.home), PLUGIN_DATA=str(self.data),
                        PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", AGY_PYTHON_EXE=sys.executable)

    def read(self):
        return json.loads(self.config.read_bytes())

    def select(self, **extra):
        return sm.apply_update(mode="lite", manage_plugins=True, lite_plugins=list(self.initial["plugins"]), **extra)

    def child(self, script, *args, stdin=""):
        proc = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts" / script), *args],
            env=self.env, input=stdin, encoding="utf-8", capture_output=True, timeout=12,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def test_damaged_state_falls_back_and_double_corruption_stops(self):
        self.select()
        self.state.write_text("{")
        self.assertEqual(sm.apply_update("normal")["pluginSync"], "restored")
        self.assertEqual(self.read(), self.initial)
        self.select()
        before = self.read()
        self.state.unlink()
        (self.data / ".mode_recovery.json").write_text("{}")
        with self.assertRaises(ValueError):
            sm.apply_update("normal")
        self.assertEqual(self.read(), before)

    def test_panel_settings_privacy_and_hook_update(self):
        caps = {"extensions": {"io.modelcontextprotocol/ui": {}, "com.google.antigravity/ui": {}}}
        calls = [{"method": "initialize", "params": {"capabilities": caps}}]
        requests = [None, {"compactThreshold": True}, {"archiveDir": r"..\unsafe"},
                    {"delegateModel": "flash", "compactThreshold": 187000}, None]
        for prefs in requests:
            calls.append({"method": "tools/call", "params": {
                "name": "app_get_mode_status" if prefs is None else "app_set_mode",
                "arguments": {} if prefs is None else {"preferences": prefs}}})
        data = "".join(json.dumps(dict(c, id=i+1, jsonrpc="2.0")) + "\n" for i,c in enumerate(calls))
        replies = [json.loads(line)["result"] for line in
                   self.child("mode_mcp_server.py", stdin=data).splitlines()]
        start = replies[1]["structuredContent"]["preferences"]
        for option in ("compactEnabled", "archiveEnabled", "codexEnabled"):
            self.assertFalse(start[option])
        self.assertTrue(replies[2]["isError"])
        self.assertTrue(replies[3]["isError"])
        last = replies[-1]["structuredContent"]
        self.assertEqual(last["preferences"]["compactThreshold"], 187000)
        self.assertIn("flash", last["activeRulesPreview"])
        self.assertIn("subagents", last["activeRulesPreview"])
        self.assertEqual(self.read(), self.initial)
        self.assertFalse((self.data / "exports").exists())

    def test_opt_in_and_restore(self):
        self.assertFalse(sm.load_state()["managePlugins"])
        self.assertEqual(sm.load_lite_plugins(), [])
        sm.apply_update(mode="lite", lite_plugins=["sample-one"])
        self.assertEqual(self.read(), self.initial)
        self.assertEqual(self.select()["pluginSync"], "disabled")
        self.assertTrue(all(item.get("enabled") is False for item in self.read()["plugins"].values()))
        self.assertEqual(sm.apply_update(mode="efficient")["pluginSync"], "restored")
        self.assertEqual(self.read(), self.initial)

    def test_restart_then_restore_before_removal(self):
        self.select()
        result = json.loads(self.child("switch_mode.py", "--restore"))
        self.assertEqual(result["pluginSync"], "restored")
        self.assertFalse(result["managePlugins"])
        self.assertEqual(result["disabledSavedCount"], 0)
        self.assertEqual(self.read(), self.initial)

    def test_staged_update_retains_settings(self):
        self.select()
        before = self.state.read_bytes()
        result = json.loads(self.child("switch_mode.py", "--status"))
        self.assertEqual(result["mode"], "lite")
        self.assertEqual(self.state.read_bytes(), before)
        sm.apply_update(mode="normal")
        self.assertEqual(self.read(), self.initial)

    def test_interruption_preserves_recovery_snapshot(self):
        with patch.object(sm, "write_state", side_effect=PermissionError("test interruption")):
            with self.assertRaises(PermissionError):
                self.select()
        self.assertTrue(sm.PENDING_SYNC_FILE.exists())
        self.assertEqual(json.loads(self.child("switch_mode.py", "--status"))["pluginSync"], "recovery_pending")
        self.child("switch_mode.py", "--restore")
        self.assertEqual(self.read(), self.initial)
        self.assertFalse(sm.PENDING_SYNC_FILE.exists())

    def test_concurrent_write_before_commit(self):
        commit = sm.config_guard.compare_replace
        def conflict(path, expected, contents, displaced):
            doc = self.read()
            doc["userSettings"]["concurrent"] = "keep"
            path.write_text(json.dumps(doc), encoding="utf-8")
            return commit(path, expected, contents, displaced)
        with patch.object(sm.config_guard, "compare_replace", conflict):
            self.assertEqual(self.select()["pluginSync"], "config_conflict")
        self.assertEqual(self.read()["plugins"], self.initial["plugins"])
        self.assertEqual(self.read()["userSettings"]["concurrent"], "keep")

    @unittest.skipUnless(os.name == "nt", "Windows native replace fixture")
    def test_late_windows_conflict(self):
        replace = sm.config_guard._replace_windows
        calls = 0
        def change(path, staged, displaced):
            nonlocal calls
            calls += 1
            if calls <= 2:
                doc = self.read()
                doc["userSettings"][f"late{calls}"] = "preserved"
                path.write_text(json.dumps(doc), encoding="utf-8")
            return replace(path, staged, displaced)
        with patch.object(sm.config_guard, "_replace_windows", change):
            self.assertEqual(self.select()["pluginSync"], "config_conflict")
        self.assertEqual(self.read()["plugins"], self.initial["plugins"])
        self.assertEqual(self.read()["userSettings"], {"marker": "unchanged", "late1":"preserved", "late2":"preserved"})

    def test_hook_initial_switch_and_compaction(self):
        def result(steps):
            return json.loads(self.child("mode_sync_hook.py", stdin=json.dumps({
                "conversationId":"mock-conversation", "initialNumSteps":steps, "lastUserInput":"TEXT-NOT-TO-PERSIST",
            })))
        self.assertIn("## Efficient", result(5)["injectSteps"][0]["systemMessage"]["systemMessage"])
        self.assertEqual(result(6), {})
        sm.apply_update(mode="lite")
        self.assertIn("## Lite", result(10)["injectSteps"][0]["systemMessage"]["systemMessage"])
        self.assertIn("injectSteps", result(1))
        stored = (self.data / ".session_modes.json").read_text(encoding="utf-8")
        self.assertNotIn("mock-conversation", stored)
        self.assertNotIn("TEXT-NOT-TO-PERSIST", stored)

    def mcp(self, capabilities):
        msgs = [
            {"id": 1, "method": "initialize", "params": {"protocolVersion":"2025-11-25", "capabilities":capabilities}},
            {"id": 2, "method": "tools/list"},
            {"id": 3, "method": "resources/read", "params":{"uri":"ui://agy-work-modes/app.html"}},
            {"id": 4, "method": "tools/call", "params":{"name":"app_set_mode", "arguments":{"mode":"normal"}}},
            {"id": 5, "method": "tools/call", "params":{"name":"open_mode_switcher", "arguments":{}}},
        ]
        stdin="\n".join(json.dumps({"jsonrpc":"2.0", **msg}) for msg in msgs)+"\n"
        return [json.loads(line)["result"] for line in self.child("mode_mcp_server.py", stdin=stdin).splitlines()]

    def test_mcp_desktop_and_plain_clients(self):
        caps = {"extensions":{"io.modelcontextprotocol/ui":{}, "com.google.antigravity/ui":{}}}
        app = self.mcp(caps)
        self.assertEqual(app[0]["serverInfo"]["version"], "2.1.0")
        self.assertEqual(len(app[1]["tools"]), 4)
        self.assertIn("id=\"card-lite\"", app[2]["contents"][0]["text"])
        self.assertEqual(app[3]["structuredContent"]["mode"], "normal")
        self.assertEqual(app[4]["structuredContent"]["serverVersion"], "2.1.0")
        plain = self.mcp({})
        self.assertEqual(len(plain[1]["tools"]), 1)
        self.assertTrue(plain[3]["isError"])


if __name__ == "__main__":
    unittest.main()
