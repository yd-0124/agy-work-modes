#!/usr/bin/env python3
"""Context usage notices and one-shot reminders after interrupted work."""

from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import preferences
import switch_mode as sm

BRAIN_DIR = sm.AGY_HOME / "antigravity" / "brain"
HEALTH_STATE_FILE = sm.DATA_DIR / "health_guard.json"
HEALTH_LOCK_FILE = sm.DATA_DIR / ".health_lock"

YELLOW_TOKENS = 165_000
YELLOW_RESET_TOKENS = 120_000
RED_TOKENS = 240_000
RED_RESET_TOKENS = 180_000

TAIL_SCAN_SIZES = (131_072, 524_288)
MAX_CONVERSATIONS = 150

CRASH_CANCEL_MIN_GAP_SEC = 150.0
CRASH_ERROR_MIN_GAP_SEC = 180.0
CRASH_TTL_SEC = 7 * 24 * 3600

CRASH_KEYWORDS = (
    "timeout",
    "deadline",
    "eof",
    "stream",
    "closed network",
    "network",
    "reset",
    "unavailable",
    "abort",
    "502",
    "504",
    "499",
    "超时",
    "断连",
    "终止",
)

def _load_state() -> dict[str, Any]:
    try:
        if HEALTH_STATE_FILE.exists():
            data = json.loads(HEALTH_STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _prune_and_save_state(state: dict[str, Any]) -> None:
    if len(state) > MAX_CONVERSATIONS:
        ordered = sorted(
            state.items(),
            key=lambda kv: float(kv[1].get("updatedAt", 0)) if isinstance(kv[1], dict) else 0.0,
            reverse=True,
        )
        state = dict(ordered[:MAX_CONVERSATIONS])
    sm.atomic_write_text(
        HEALTH_STATE_FILE,
        json.dumps(state, ensure_ascii=False),
    )


def _parse_iso_epoch(ts_str: str) -> float | None:
    if not ts_str or not isinstance(ts_str, str):
        return None
    try:
        return datetime.fromisoformat(ts_str.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def _extract_tokens(obj: dict[str, Any]) -> int | None:
    if obj.get("type") != "PLANNER_RESPONSE":
        return None
    inp = obj.get("input_tokens")
    cache = obj.get("cache_read_tokens", 0)
    if inp is None and isinstance(obj.get("usage"), dict):
        usage = obj["usage"]
        inp = usage.get("input_tokens")
        cache = usage.get("cache_read_tokens", 0)
    if isinstance(inp, (int, float)) and inp >= 0:
        cache_val = int(cache) if isinstance(cache, (int, float)) and cache >= 0 else 0
        total = int(inp) + cache_val
        return total if total > 0 else None
    return None


def _resolve_transcript_path(payload: dict[str, Any], conv_id: str) -> Path | None:
    raw = str(payload.get("transcriptPath") or "").strip()
    if raw:
        return Path(raw)
    if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", conv_id):
        return BRAIN_DIR / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
    return None


def inspect_transcript_tail(
    transcript_path: Path | None,
    *,
    need_tokens: bool = True,
    need_last_done_ts: bool = False,
) -> tuple[int | None, float | None]:
    """Bounded reverse-tail scan of transcript.jsonl (typically < 1 ms)."""
    if transcript_path is None:
        return (None, None)
    try:
        st = transcript_path.stat()
    except OSError:
        return (None, None)

    file_size = st.st_size
    if file_size <= 0:
        return (None, None)

    tokens: int | None = None
    last_done_ts: float | None = None

    try:
        with transcript_path.open("rb") as fh:
            for chunk_size in TAIL_SCAN_SIZES:
                start = max(0, file_size - chunk_size)
                fh.seek(start)
                raw = fh.read(file_size - start)
                if start > 0:
                    nl = raw.find(b"\n")
                    if nl == -1:
                        continue
                    raw = raw[nl + 1 :]

                for line in reversed(raw.splitlines()):
                    if not line:
                        continue
                    want_tok = (
                        need_tokens
                        and tokens is None
                        and b'"PLANNER_RESPONSE"' in line
                        and (b'"input_tokens"' in line or b'"usage"' in line)
                    )
                    want_ts = (
                        need_last_done_ts
                        and last_done_ts is None
                        and b'"DONE"' in line
                        and b'"created_at"' in line
                    )
                    if not want_tok and not want_ts:
                        continue
                    try:
                        obj = json.loads(line.decode("utf-8", errors="replace"))
                    except Exception:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    if want_tok:
                        extracted = _extract_tokens(obj)
                        if extracted is not None:
                            tokens = extracted
                    if want_ts and obj.get("status") == "DONE":
                        ts_val = _parse_iso_epoch(obj.get("created_at", ""))
                        if ts_val is not None:
                            last_done_ts = ts_val
                    if (not need_tokens or tokens is not None) and (
                        not need_last_done_ts or last_done_ts is not None
                    ):
                        return (tokens, last_done_ts)
                if start == 0:
                    break
    except Exception:
        pass

    return (tokens, last_done_ts)


def _compute_next_level(current_level: int, tokens: int) -> tuple[int, str]:
    """Return (new_level, action) where action is 'none' | 'reset' | 'yellow' | 'red'."""
    if current_level >= 2 and tokens < RED_RESET_TOKENS:
        new_level = 1 if tokens >= YELLOW_RESET_TOKENS else 0
        return (new_level, "reset")
    if current_level == 1 and tokens < YELLOW_RESET_TOKENS:
        return (0, "reset")
    if tokens >= RED_TOKENS and current_level < 2:
        return (2, "red")
    if tokens >= YELLOW_TOKENS and current_level < 1:
        return (1, "yellow")
    return (current_level, "none")


def _notice(user_text: str, model_text: str = "") -> dict[str, Any]:
    return {"systemMessage": {"systemMessage": model_text, "metadata": {"user_markdown": user_text}}}


def _context_notice(tokens: int, high: bool) -> dict[str, Any]:
    usage = f"当前会话上下文约为 {tokens:,} tokens。"
    if high:
        return _notice("**高上下文预警**　" + usage + "建议保存当前进展并执行 `/compact`。",
                       usage + "请在完成当前步骤后提醒用户压缩上下文或交接至新会话。")
    return _notice("**上下文用量提醒**　" + usage + "可在本阶段结束时保存关键进展并执行 `/compact`。")


def _failure_notice(crash: dict[str, Any]) -> dict[str, Any]:
    count = int(crash.get("count", 1))
    label = {"ERROR": "执行异常", "USER_CANCELED": "长时间等待后取消",
             "MAX_TOKEN_BUDGET_EXCEEDED": "超出 token 预算"}.get(crash.get("terminationReason"), "执行中断")
    repeat = f"相同中断已连续发生 {count} 次。" if count > 1 else ""
    message = f"上一轮因{label}中断。{repeat}继续前请核对已有结果，定位原因后再重试。"
    return _notice("**执行恢复提醒**　" + message, message)


def evaluate_pre_invocation(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Evaluate crash latch and context watermark before a model invocation. Fail-open."""
    try:
        conv_id = str(payload.get("conversationId") or "").strip()
        if not conv_id or not preferences.load()["healthEnabled"]:
            return []

        now = time.time()
        fast_state = _load_state()
        fast_entry = fast_state.get(conv_id)
        if not isinstance(fast_entry, dict):
            fast_entry = {}

        raw_crash = fast_entry.get("pendingCrash")
        has_valid_crash = (
            isinstance(raw_crash, dict)
            and (now - float(raw_crash.get("ts", 0))) <= CRASH_TTL_SEC
        )
        warned_level = int(fast_entry.get("warnedLevel") or 0)

        transcript_path = _resolve_transcript_path(payload, conv_id)
        tokens, _ = inspect_transcript_tail(
            transcript_path, need_tokens=True, need_last_done_ts=False
        )

        action = "none"
        new_level = warned_level
        if tokens is not None:
            new_level, action = _compute_next_level(warned_level, tokens)

        # Lock-free fast path: zero locks and zero disk writes on unchanged normal turns.
        if not has_valid_crash and action == "none":
            return []

        with sm.file_lock(HEALTH_LOCK_FILE, timeout=1.5):
            state = _load_state()
            entry = state.get(conv_id)
            if not isinstance(entry, dict):
                entry = {}

            crash_obj = entry.pop("pendingCrash", None)
            valid_crash = (
                isinstance(crash_obj, dict)
                and (now - float(crash_obj.get("ts", 0))) <= CRASH_TTL_SEC
            )

            cur_level = int(entry.get("warnedLevel") or 0)
            cur_action = "none"
            cur_new_level = cur_level
            if tokens is not None:
                cur_new_level, cur_action = _compute_next_level(cur_level, tokens)

            if not valid_crash and cur_action == "none":
                return []

            if cur_action != "none" and (not valid_crash or cur_action == "reset"):
                entry["warnedLevel"] = cur_new_level
            entry["updatedAt"] = now
            state[conv_id] = entry
            _prune_and_save_state(state)

        # Emit at most one concise step per invocation (crash recovery takes priority).
        if valid_crash:
            return [_failure_notice(crash_obj)]
        if cur_action in ("red", "yellow") and tokens is not None:
            return [_context_notice(tokens, cur_action == "red")]
        return []
    except Exception as exc:
        preferences.report("health", exc)
        return []


def record_stop_event(payload: dict[str, Any]) -> None:
    """Arm or clear the crash/timeout circuit breaker when the execution loop stops. Fail-open."""
    try:
        conv_id = str(payload.get("conversationId") or "").strip()
        if not conv_id or not preferences.load()["healthEnabled"]:
            return

        reason_code = str(payload.get("terminationReason") or "").strip().upper()
        if not reason_code:
            return
        error_text = str(payload.get("error") or "").strip()
        now = time.time()

        if reason_code == "NO_TOOL_CALL":
            fast_state = _load_state()
            fast_entry = fast_state.get(conv_id)
            if not isinstance(fast_entry, dict) or not ({"pendingCrash", "failureRun"} & fast_entry.keys()):
                return
            with sm.file_lock(HEALTH_LOCK_FILE, timeout=1.5):
                state = _load_state()
                entry = state.get(conv_id)
                if isinstance(entry, dict) and ("pendingCrash" in entry or "failureRun" in entry):
                    entry.pop("pendingCrash", None)
                    entry.pop("failureRun", None)
                    entry["updatedAt"] = now
                    state[conv_id] = entry
                    _prune_and_save_state(state)
            return

        should_arm = False

        if reason_code == "MAX_TOKEN_BUDGET_EXCEEDED":
            should_arm = True
        elif reason_code == "ERROR":
            err_lower = error_text.lower()
            if not error_text or any(kw in err_lower for kw in CRASH_KEYWORDS):
                should_arm = True
            else:
                transcript_path = _resolve_transcript_path(payload, conv_id)
                _, last_done_ts = inspect_transcript_tail(
                    transcript_path, need_tokens=False, need_last_done_ts=True
                )
                if last_done_ts is not None and (now - last_done_ts) >= CRASH_ERROR_MIN_GAP_SEC:
                    should_arm = True
        elif reason_code == "USER_CANCELED":
            transcript_path = _resolve_transcript_path(payload, conv_id)
            _, last_done_ts = inspect_transcript_tail(
                transcript_path, need_tokens=False, need_last_done_ts=True
            )
            if last_done_ts is not None and (now - last_done_ts) >= CRASH_CANCEL_MIN_GAP_SEC:
                should_arm = True

        if not should_arm:
            return

        with sm.file_lock(HEALTH_LOCK_FILE, timeout=1.5):
            state = _load_state()
            entry = state.get(conv_id)
            if not isinstance(entry, dict):
                entry = {}
            fingerprint = hashlib.sha256((reason_code + ":" + error_text.strip().lower()).encode()).hexdigest()
            run = entry.get("failureRun") or {}
            same = run.get("key") == fingerprint and 0 <= now - run.get("ts", 0) <= 1800
            count = run.get("count", 0) + 1 if same else 1
            entry["failureRun"] = {"key": fingerprint, "ts": now, "count": count}
            entry["pendingCrash"] = {
                "ts": now,
                "terminationReason": reason_code,
                "count": count,
            }
            entry["updatedAt"] = now
            state[conv_id] = entry
            _prune_and_save_state(state)
    except Exception as exc:
        preferences.report("health", exc)
        return
