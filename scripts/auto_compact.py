"""Request the native /compact action after an eligible conversation finishes."""
import json
import mmap
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import preferences
import switch_mode as sm

SCRIPT = Path(__file__).resolve()
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
REASONS = {
    "inactive": "未找到唯一可见的目标会话", "editor": "无法确认输入框",
    "identity": "无法确认目标会话或命令", "busy": "会话未空闲", "draft": "输入框有草稿",
    "changed": "会话或设置已变化", "failed": "请求未发送", "offline": "无法连接本机 AGY",
    "unsupported": "缺少兼容运行环境或客户端接口", "unconfirmed": "未检测到新的压缩记录",
    "pending": "等待确认", "success": "已检测到新的压缩记录",
}


def sessions():
    path = sm.DATA_DIR / ".compact_sessions.json"
    return json.loads(path.read_text("utf-8")) if path.exists() else {}


def write(data):
    recent = sorted(data.items(), key=lambda pair: pair[1]["time"], reverse=True)[:200]
    sm.atomic_write_text(sm.DATA_DIR / ".compact_sessions.json", json.dumps(dict(recent)))


def lock():
    return sm.file_lock(sm.DATA_DIR / ".compact_lock", timeout=2)


def result(entry):
    if entry["result"] == "pending" and time.time() - entry["time"] > 150:
        return "unconfirmed"
    return entry["result"]


def last():
    try:
        cid, entry = next(iter(sessions().items()))
        return f"{cid[:8]} · {REASONS[result(entry)]}"
    except (OSError, ValueError, TypeError, KeyError, StopIteration, AttributeError):
        return ""


def log_path(cid):
    if not isinstance(cid, str) or str(uuid.UUID(cid)) != cid:
        raise ValueError("invalid conversation ID")
    return sm.AGY_HOME / "antigravity" / "brain" / cid / ".system_generated/logs/transcript.jsonl"


def tail(path, start=0):
    with path.open("rb") as stream:
        size = stream.seek(0, 2)
        offset = max(start, size - 1_048_576)
        stream.seek(offset)
        if offset > start:
            stream.readline()
        for line in reversed(stream.readlines()):
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                yield event


def tokens(event):
    usage = event if event.get("input_tokens") is not None else event.get("usage")
    if not isinstance(usage, dict):
        return 0
    inp, cache = usage.get("input_tokens"), usage.get("cache_read_tokens", 0)
    if type(inp) is not int or type(cache) is not int or min(inp, cache) < 0:
        return 0
    return inp + cache


def on_stop(payload):
    opt = preferences.load()
    if (not opt["compactEnabled"] or payload.get("terminationReason") != "NO_TOOL_CALL"
            or payload.get("continuationActive")):
        return
    cid = payload.get("conversationId")
    try:
        path = log_path(cid)
        if payload.get("transcriptPath") and Path(payload["transcriptPath"]).resolve() != path.resolve():
            return
        stat = path.stat()
        if abs(time.time() - stat.st_mtime) > 120:
            return
        with path.open("rb") as stream:
            first = json.loads(stream.readline(1_048_576))
        if not isinstance(first, dict) or (first.get("type"), first.get("source")) != ("USER_INPUT", "USER_EXPLICIT"):
            return
        types = {"USER_INPUT", "PLANNER_RESPONSE", "CHECKPOINT", "ERROR_MESSAGE"}
        latest = next((event for event in tail(path) if event.get("type") in types), {})
        if latest.get("type") != "PLANNER_RESPONSE" or latest.get("status") != "DONE" or latest.get("tool_calls"):
            return
        count = tokens(latest)
        if count <= 0:
            return
        limit = opt["compactThreshold"]
        with lock():
            data = sessions()
            old = data.get(cid)
            if old and result(old) == "pending":
                return
            if count < limit:
                if old and count <= limit * 0.8:
                    del data[cid]
                    write(data)
                return
            if old and (old["limit"] == limit or time.time() - old["time"] < 300):
                return
            key = uuid.uuid4().hex
            data[cid] = dict(time=time.time(), limit=limit, result="pending", key=key,
                             size=stat.st_size, stamp=f"{stat.st_size}:{stat.st_mtime_ns}")
            write(data)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return
    try:
        subprocess.Popen([sys.executable, "-B", "-X", "utf8", str(SCRIPT), cid, key],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=HIDDEN, close_fds=True, cwd=SCRIPT.parent)
    except OSError:
        finish(cid, key, "offline")


def finish(cid, key, code):
    with lock():
        data = sessions()
        if data.get(cid, {}).get("key") == key:
            data[cid]["result"] = code
            write(data)


def electron_node_enabled(path):
    # Electron's V1 fuse wire starts with version, count, then RunAsNode.
    # Check it before launching the executable to avoid opening the desktop app.
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        marker = b"dL7pKGdnNz796PbbjQWNKmHXBZaB9tsX"
        pos = data.find(marker)
        wire = data[pos + len(marker):pos + len(marker) + 3]
        return pos >= 0 and len(wire) == 3 and wire[0] == 1 and wire[1] >= 1 and wire[2:] == b"1"


def runtimes():
    node = shutil.which("node")
    if node:
        yield node, os.environ.copy()
    if os.name != "nt":
        return
    roots = []
    if os.environ.get("LOCALAPPDATA"):
        roots.append(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Antigravity")
    if os.environ.get("ProgramFiles"):
        roots.append(Path(os.environ["ProgramFiles"]) / "Antigravity")
    for root in roots:
        bundled = root / "resources/bin/node.exe"
        if bundled.is_file():
            yield str(bundled), os.environ.copy()
        electron = root / "Antigravity.exe"
        if electron.is_file() and electron_node_enabled(electron):
            yield str(electron), dict(os.environ, ELECTRON_RUN_AS_NODE="1")


def send(cid, path, entry):
    probe = "process.exit(Number(process.versions.node.split('.')[0])>=22 && typeof WebSocket==='function' ? 0 : 1)"
    for executable, env in runtimes():
        try:
            common = dict(capture_output=True, creationflags=HIDDEN, env=env, stdin=subprocess.DEVNULL)
            if subprocess.run([executable, "-e", probe], timeout=4, **common).returncode:
                continue
        except (OSError, subprocess.TimeoutExpired):
            continue
        proc = subprocess.run([executable, str(SCRIPT.with_name("compact_bridge.mjs")), cid,
                               entry["stamp"], str(entry["limit"]), str(path),
                               str(sm.DATA_DIR / "preferences.json"), "--send"],
                              timeout=13, **common)
        reply = proc.stdout.decode("utf-8", errors="replace").strip()
        if reply == "sent" or reply in REASONS and reply not in {"success", "pending"}:
            return reply
        return "unconfirmed"
    return "unsupported"


def worker(cid, key):
    entry = sessions().get(cid, {})
    if entry.get("key") != key or result(entry) != "pending":
        return
    code = "offline"
    try:
        path = log_path(cid)
        time.sleep(1.5)
        code = send(cid, path, entry)
        if code == "sent":
            code = "unconfirmed"
            for _ in range(50):
                time.sleep(2)
                if any(e.get("type") == "CHECKPOINT" and e.get("status") == "DONE"
                       for e in tail(path, entry["size"])):
                    code = "success"
                    break
    except (OSError, ValueError, subprocess.SubprocessError):
        code = "unconfirmed"
    finally:
        finish(cid, key, code)


def notice(cid):
    if not preferences.load()["compactEnabled"]:
        return []
    try:
        if cid not in sessions():
            return []
        with lock():
            data = sessions()
            entry = data.get(cid)
            if not entry or entry.get("notified") or result(entry) in {"success", "pending"}:
                return []
            msg = f"自动压缩未确认完成（{REASONS[result(entry)]}）。如上下文仍较长，可手动执行 /compact。"
            entry["notified"] = True
            write(data)
            return [{"systemMessage": {"systemMessage": msg, "metadata": {"user_markdown": msg}}}]
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return []


if __name__ == "__main__" and len(sys.argv) == 3:
    worker(*sys.argv[1:])
