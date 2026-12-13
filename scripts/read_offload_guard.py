#!/usr/bin/env python3
"""PreToolUse(read_file) guard: offload heavy visual/large-file reads to subagents.

Design invariants:
- Never blocks subagent conversations (only guards main conversations with USER_EXPLICIT input).
- Always allows user-uploaded screenshots (.user_uploaded), plugin/skill docs, small files,
  bounded slices (<= 300 lines), and explicit user bypass phrases.
- Fail-open on any error: always returns {"decision": "allow"} rather than breaking read_file.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any

import health_guard as hg
import preferences
import switch_mode as sm

READ_GUARD_STATE_FILE = sm.DATA_DIR / "read_guard.json"
READ_GUARD_LOCK_FILE = sm.DATA_DIR / ".read_guard_lock"

MEDIA_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".pdf"})
MAX_SLICE_LINES = 300
HIGH_CTX_TOKENS = 120_000
LARGE_BYTES = 30_000
MEDIUM_BYTES = 15_000
MAX_TRACKED_CONVS = 100

BYPASS_PHRASES = (
    "主会话直接看",
    "直接读取",
    "主会话读取",
    "不要派子智能体",
    "不用子智能体",
    "强制读取",
    "read directly",
    "read it directly",
    "read the file directly",
    "do not delegate",
    "don't delegate",
)

def _allow() -> dict[str, Any]:
    return {"decision": "allow"}


def _deny(reason: str) -> dict[str, Any]:
    return {"decision": "deny", "reason": reason}


def _is_main_user_conversation(transcript_path: Path | None) -> bool:
    """Return True only when transcript starts with an explicit user input (not a subagent)."""
    if transcript_path is None:
        return False
    try:
        if not transcript_path.is_file():
            return False
        with transcript_path.open("rb") as fh:
            row = json.loads(fh.readline(65_536))
        return row.get("source") == "USER_EXPLICIT" and row.get("type") == "USER_INPUT"
    except Exception:
        return False


def _is_whitelisted_path(path_str: str) -> bool:
    norm = path_str.replace("/", "\\").lower()
    if "\\.user_uploaded\\" in norm:
        return True
    if "\\.gemini\\antigravity\\builtin\\" in norm:
        return True
    if "\\.gemini\\config\\plugins\\" in norm:
        return True
    return False


def _load_read_state() -> dict[str, Any]:
    try:
        if READ_GUARD_STATE_FILE.exists():
            data = json.loads(READ_GUARD_STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _latest_user_turn(path: Path) -> tuple[str | None, str]:
    with path.open("rb") as stream:
        end = stream.seek(0, 2)
        start = max(0, end - 524_288)
        stream.seek(start)
        if start:
            stream.readline()
        rows = stream.read(end - stream.tell()).splitlines(keepends=True)
    for raw in reversed(rows):
        end -= len(raw)
        if b'"USER_EXPLICIT"' not in raw:
            continue
        row = json.loads(raw)
        if row.get("source") == "USER_EXPLICIT" and row.get("type") == "USER_INPUT":
            # Offsets distinguish repeated prompts even without a host-provided step index.
            return f"{end}:{hashlib.sha256(raw).hexdigest()}", str(row.get("content") or "")
    return None, ""


def _batch_limit(conv_id, turn, target, kind, limit):
    if turn is None:
        return False
    key = hashlib.sha256(str(target.resolve()).casefold().encode()).hexdigest()
    with sm.file_lock(READ_GUARD_LOCK_FILE, timeout=1.0):
        state = _load_read_state()
        entry = state.get(conv_id) or {}
        if entry.get("turn") != turn:
            entry = {"turn": turn}
        seen = entry.setdefault(kind, [])
        if key in seen:
            return False
        if len(seen) >= limit - 1:
            return True
        seen.append(key)
        entry["updatedAt"] = time.time()
        state[conv_id] = entry
        kept = sorted(state.items(), key=lambda p: p[1].get("updatedAt", 0), reverse=True)
        sm.atomic_write_text(READ_GUARD_STATE_FILE, json.dumps(dict(kept[:MAX_TRACKED_CONVS])))
        return False


def _to_int(val: Any) -> int | None:
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    if isinstance(val, str) and val.strip().isdigit():
        return int(val.strip())
    return None


def evaluate_read_tool(payload: dict[str, Any]) -> dict[str, Any]:
    """Evaluate a PreToolUse(read_file) payload. Always fail-open to allow."""
    try:
        settings = preferences.load()
        if not settings["offloadEnabled"] or sm.load_state()["mode"] not in {"efficient", "lite"}:
            return _allow()
        tool_call = payload.get("toolCall")
        if not isinstance(tool_call, dict):
            return _allow()
        if tool_call.get("name") not in {None, "read_file"}:
            return _allow()
        args = tool_call.get("args")
        if not isinstance(args, dict):
            return _allow()

        raw_path = str(args.get("Path") or args.get("path") or "").strip()
        if not raw_path or _is_whitelisted_path(raw_path):
            return _allow()

        last_user = str(payload.get("lastUserInput") or "")
        if any(phrase in last_user.casefold() for phrase in BYPASS_PHRASES):
            return _allow()

        conv_id = str(payload.get("conversationId") or "").strip()
        transcript_path = hg._resolve_transcript_path(payload, conv_id)
        if not conv_id or not _is_main_user_conversation(transcript_path):
            # Subagent or brand-new/unknown conversation: never block.
            return _allow()

        turn, prompt = _latest_user_turn(transcript_path)
        if not last_user and any(phrase in prompt.casefold() for phrase in BYPASS_PHRASES):
            return _allow()

        target = Path(raw_path)
        try:
            st = target.stat()
        except OSError:
            return _allow()
        if not target.is_file():
            return _allow()

        ext = target.suffix.lower()
        tokens, _ = hg.inspect_transcript_tail(
            transcript_path, need_tokens=True, need_last_done_ts=False
        )
        high_ctx = tokens is not None and tokens >= HIGH_CTX_TOKENS

        model = settings.get("delegateModel")
        model_hint = f"委派时使用所选模型 {model}。" if model else ""

        # Media / PDF offload check
        if ext in MEDIA_EXTS:
            if high_ctx or _batch_limit(conv_id, turn, target, "media", 2):
                ctx_desc = f"当前主上下文约 {tokens // 1000}k tokens" if high_ctx else "检测到单轮批量读图"
                return _deny(
                    f"{ctx_desc}。请委派子智能体审阅图片或 PDF，并回传相关结论。"
                    + model_hint + "如需在主会话查看，用户可指定“直接读取”。"
                )
            return _allow()

        # 2. Large text / code / log offload check
        start_line = _to_int(args.get("StartLine") if "StartLine" in args else args.get("startLine"))
        end_line = _to_int(args.get("EndLine") if "EndLine" in args else args.get("endLine"))
        if start_line is not None and end_line is not None and end_line >= start_line >= 1:
            if (end_line - start_line + 1) <= MAX_SLICE_LINES:
                return _allow()

        file_size = st.st_size
        lines = 0
        if file_size <= LARGE_BYTES:
            with target.open("rb") as f:
                lines = len(f.read(LARGE_BYTES + 1).splitlines())
        large = file_size > LARGE_BYTES or lines > 600
        medium = file_size >= MEDIUM_BYTES or lines >= 300
        if large or (medium and _batch_limit(conv_id, turn, target, "texts", 3)):
            kb = file_size / 1000.0
            return _deny(
                f"整篇或批量读取达到分流阈值（当前文件约 {kb:.1f} KB）。"
                f"可用 StartLine 和 EndLine 读取最多 {MAX_SLICE_LINES} 行，或委派子智能体提取相关内容。"
                + model_hint + "如需整篇查看，用户可指定“直接读取”。"
            )

        return _allow()
    except Exception as exc:
        preferences.report("read", exc)
        return _allow()


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        payload = {}
    result = evaluate_read_tool(payload)
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        print('{"decision": "allow"}')
        sys.exit(0)
