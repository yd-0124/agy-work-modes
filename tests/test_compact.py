import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import auto_compact as compact


class CompactTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        config = patch.multiple(compact.sm, AGY_HOME=self.home, DATA_DIR=self.home / "data")
        config.start()
        self.addCleanup(config.stop)
        self.cid = str(uuid.uuid4())
        self.path = compact.log_path(self.cid)
        self.path.parent.mkdir(parents=True)
        self.payload = {"conversationId": self.cid, "terminationReason": "NO_TOOL_CALL"}
        self.append(type="USER_INPUT", source="USER_EXPLICIT")
        self.append(type="PLANNER_RESPONSE", status="DONE", input_tokens=12000)
        mock = patch.object(compact.subprocess, "Popen")
        self.spawn = mock.start()
        self.addCleanup(mock.stop)

    def append(self, **entry):
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry) + "\n")

    def enable(self):
        data = compact.sm.DATA_DIR
        data.mkdir(exist_ok=True)
        (data / "preferences.json").write_text(json.dumps({
            "compactEnabled": True, "compactThreshold": 10000
        }), encoding="utf-8")

    def test_eligibility_and_default(self):
        compact.on_stop(self.payload)
        self.enable()
        for extra in ({"conversationId": "../wrong"}, {"continuationActive": True},
                      {"terminationReason": "CANCEL"}, {"transcriptPath": str(self.home)}):
            compact.on_stop({**self.payload, **extra})
        self.append(type="PLANNER_RESPONSE", status="DONE", input_tokens=20000, tool_calls=["test"])
        compact.on_stop(self.payload)
        self.spawn.assert_not_called()

    def test_threshold_crossing_and_notice(self):
        self.enable()
        compact.on_stop(self.payload)
        entry = compact.sessions()[self.cid]
        compact.on_stop(self.payload)
        self.spawn.assert_called_once()
        compact.finish(self.cid, entry["key"], "busy")
        compact.on_stop(self.payload)
        self.spawn.assert_called_once()
        self.assertIn("未空闲", compact.notice(self.cid)[0]["systemMessage"]["systemMessage"])
        self.assertEqual(compact.notice(self.cid), [])
        self.append(type="PLANNER_RESPONSE", status="DONE", input_tokens=8000)
        compact.on_stop(self.payload)
        self.append(type="PLANNER_RESPONSE", status="DONE", usage={"input_tokens": 3000, "cache_read_tokens": 7000})
        compact.on_stop(self.payload)
        self.assertEqual(self.spawn.call_count, 2)

    def test_confirmation_requires_new_completed_checkpoint(self):
        self.enable()
        self.append(type="CHECKPOINT", status="DONE")
        self.append(type="PLANNER_RESPONSE", status="DONE", input_tokens=13000)
        compact.on_stop(self.payload)
        key = compact.sessions()[self.cid]["key"]
        with patch.object(compact, "send", return_value="sent"), patch.object(compact.time, "sleep"):
            self.append(type="CHECKPOINT", status="PENDING")
            compact.worker(self.cid, key)
        self.assertEqual(compact.sessions()[self.cid]["result"], "unconfirmed")

    def test_success_and_unavailable_runtime(self):
        self.enable()
        compact.on_stop(self.payload)
        entry = compact.sessions()[self.cid]
        with patch.object(compact, "runtimes", return_value=[]):
            self.assertEqual(compact.send(self.cid, self.path, entry), "unsupported")

        def simulate_send(*args):
            self.append(type="CHECKPOINT", status="DONE")
            return "sent"
        with patch.object(compact, "send", side_effect=simulate_send), patch.object(compact.time, "sleep"):
            compact.worker(self.cid, entry["key"])
        self.assertEqual(compact.sessions()[self.cid]["result"], "success")
        self.assertEqual(compact.notice(self.cid), [])
        self.assertIn("已检测", compact.last())


class RendererTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js required for renderer fixture")
    def test_fixture(self):
        bridge = (ROOT / "scripts/compact_bridge.mjs").as_uri()
        js = """
          import assert from 'node:assert/strict';
          const {attempt} = await import(BRIDGE);
          const id='example', state={conversationId:id, status:1, pendingAgentMessages:[]};
          let sent=0;
          const ctx={cascadeContext:{state:{agentStateProvider:{getState:()=>state}}},
                     'slashCommand:compact':true, sendMessage:()=>{sent++;return {status:'sent'}}};
          const editor={textContent:'',querySelector:()=>null,getClientRects:()=>[{}],
                        __reactFiber$test:{tag:10,memoizedProps:{value:ctx}}};
          globalThis.document={visibilityState:'visible',hasFocus:()=>true,querySelectorAll:()=>[editor]};
          globalThis.location={pathname:'/c/'+id};
          assert.equal(await attempt(id,false),'ready');
          document.hasFocus=()=>false; assert.equal(await attempt(id,true),'inactive');
          document.hasFocus=()=>true; editor.textContent=' '; assert.equal(await attempt(id,true),'draft');
          editor.textContent=''; state.conversationId='other'; assert.equal(await attempt(id,true),'identity');
          state.conversationId=id; state.pendingAgentMessages=[{}]; assert.equal(await attempt(id,true),'busy');
          state.pendingAgentMessages=[]; assert.equal(sent,0);
          assert.equal(await attempt(id,true),'sent'); assert.equal(sent,1);
        """.replace("BRIDGE", json.dumps(bridge))
        subprocess.run([shutil.which("node"), "--input-type=module", "-e", js], check=True, timeout=10)


if __name__ == "__main__":
    unittest.main()
