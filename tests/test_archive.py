import json
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import archive_chat as archive


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        home = self.root / "home"
        data = self.root / "data"
        self.folder = data / "exports"
        self.settings = {"archiveEnabled": True, "archiveDir": ""}
        for handle in (patch.object(archive.sm, "AGY_HOME", home),
                       patch.object(archive.sm, "DATA_DIR", data),
                       patch.object(archive.preferences, "load", return_value=self.settings)):
            handle.start()
            self.addCleanup(handle.stop)

    def source(self, cid):
        src = archive.sm.AGY_HOME / "antigravity" / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
        src.parent.mkdir(parents=True, exist_ok=True)
        return src

    def append(self, file, *rows):
        with file.open("ab") as stream:
            for row in rows:
                stream.write(json.dumps(row).encode() + b"\n")

    def run_stop(self, cid="main", **event):
        archive.on_stop({"conversationId": cid, **event})

    def user(self, text):
        return dict(type="USER_INPUT", source="USER_EXPLICIT", content=text)

    def answer(self, text, **extra):
        return dict(type="PLANNER_RESPONSE", status="DONE", content=text, **extra)

    def markdown(self, cid="main"):
        return (self.folder / f"conversation-{cid}.md").read_text(encoding="utf-8")

    def test_public_content_only_and_disabled(self):
        src = self.source("main")
        self.append(src, self.answer("PRIVATE-start"), self.user(
            "<ADDITIONAL_METADATA>PRIVATE-env</ADDITIONAL_METADATA><USER_REQUEST>题目</USER_REQUEST>"),
            dict(type="CHECKPOINT", content="PRIVATE-checkpoint"), self.answer("PRIVATE-analysis", channel="analysis"),
            self.answer("阶段", thinking="PRIVATE-thought", tool_calls=["PRIVATE-tool"]),
            self.answer("PRIVATE-reasoning", isThinking=True), self.answer("答复"))
        self.settings["archiveEnabled"] = False
        self.run_stop()
        self.assertFalse(self.folder.exists())
        self.settings["archiveEnabled"] = True
        self.run_stop()
        text = self.markdown()
        for public in ("题目", "阶段", "答复"):
            self.assertIn(public, text)
        for item in self.folder.rglob("*"):
            if item.is_file():
                self.assertNotIn(b"PRIVATE", item.read_bytes())

    def test_incremental_partial_line_repeated_hook_and_index_rebuild(self):
        src = self.source("main")
        self.append(src, self.user("first"))
        self.run_stop()
        size = src.stat().st_size
        record = json.dumps(self.answer("next")).encode()
        with src.open("ab") as stream:
            stream.write(record[:10])
        with patch.object(archive, "_read_updates", wraps=archive._read_updates) as reads:
            self.run_stop()
            self.assertEqual(reads.call_args.args[1], size)
        self.assertNotIn("next", self.markdown())
        with src.open("ab") as stream:
            stream.write(record[10:] + b"\n")
        self.run_stop()
        (self.folder / "INDEX.md").unlink()
        self.run_stop()
        self.assertEqual(self.markdown().count("next"), 1)
        self.assertIn("conversation-main.md", (self.folder / "INDEX.md").read_text(encoding="utf-8"))
        src.write_bytes(b"")
        self.append(src, self.user("replacement"))
        self.run_stop()
        self.assertIn("replacement", self.markdown())
        self.assertNotIn("first", self.markdown())

    def test_limits_main_session_and_paths(self):
        src = self.source("main")
        self.append(src, self.answer("no user"))
        self.run_stop()
        self.assertFalse((self.folder / "conversation-main.md").exists())
        self.append(src, self.user("hello"))
        self.run_stop(isSubAgent=True)
        self.run_stop(transcriptPath=str(self.root / "other.jsonl"))
        self.run_stop("../main")
        self.assertFalse((self.folder / "conversation-main.md").exists())
        self.settings["archiveDir"] = "../outside"
        with self.assertRaises(ValueError):
            self.run_stop()

    def test_concurrent_sessions_and_truncated_public_fields(self):
        for cid in ("first", "second"):
            src = self.source(cid)
            self.append(src, self.user("question"), self.answer("short", truncated_fields=["content"], step_index=5))
            self.append(src.with_name("transcript_full.jsonl"), self.answer("complete", step_index=5,
                        thinking="PRIVATE-full"))
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(self.run_stop, ("first", "second", "first", "first")))
        for cid in ("first", "second"):
            text = self.markdown(cid)
            self.assertEqual(text.count("complete"), 1)
            self.assertNotIn("short", text)
            self.assertNotIn("PRIVATE", text)
            self.assertIn(cid, (self.folder / "INDEX.md").read_text(encoding="utf-8"))

    def test_unrelated_archive_is_preserved(self):
        self.append(self.source("main"), self.user("hello"))
        self.folder.mkdir(parents=True)
        out = self.folder / "conversation-main.md"
        out.write_text("existing")
        with self.assertRaises(ValueError):
            self.run_stop()
        self.assertEqual(out.read_text(), "existing")


if __name__ == "__main__":
    unittest.main()
