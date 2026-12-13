"""Apply the selected profile through the Antigravity PreInvocation hook."""

import hashlib
import json
import sys

import preferences
import switch_mode as modes


CACHE_FILE = modes.DATA_DIR / ".session_modes.json"


def profile(event):
    conversation = event.get("conversationId")
    if not isinstance(conversation, str) or not conversation:
        return {}
    key = hashlib.sha256(conversation.encode("utf-8")).hexdigest()
    count = event.get("initialNumSteps")
    with modes.file_lock(timeout=2):
        mode = modes.load_state()["mode"]
        rules = modes.rules_text(mode)
        revision = hashlib.sha256(rules.encode("utf-8")).hexdigest()
        applied = modes.read_json(CACHE_FILE, {})
        if not isinstance(applied, dict):
            applied = {}
        last = applied.get(key) or {}
        previous_count = last.get("count") if isinstance(last, dict) else None
        if isinstance(last, dict) and last.get("revision") == revision and (
            not isinstance(count, int) or not isinstance(previous_count, int) or count >= previous_count
        ):
            return {}
        applied.pop(key, None)
        applied[key] = {"revision": revision, "count": count}
        modes.atomic_write_text(CACHE_FILE, json.dumps(dict(list(applied.items())[-200:])))
    return {"injectSteps": [{"systemMessage": {"systemMessage":
        "Use this AGY Work Modes profile for the current invocation and subsequent turns. "
        "It supersedes earlier AGY Work Modes profile text.\n\n" + rules
    }}]}


def main():
    event = json.load(sys.stdin)
    result = profile(event)
    cid = event.get("conversationId")
    if not isinstance(cid, str) or not cid:
        return result
    options = preferences.load()
    if options["healthEnabled"]:
        try:
            import health_guard
            steps = health_guard.evaluate_pre_invocation(event)
            if steps:
                result.setdefault("injectSteps", []).extend(steps)
        except Exception as exc:
            preferences.report("health", exc)
    if options["compactEnabled"]:
        try:
            import auto_compact
            steps = auto_compact.notice(cid)
            if steps:
                result.setdefault("injectSteps", []).extend(steps)
        except Exception as exc:
            preferences.report("compact", exc)
    return result


if __name__ == "__main__":
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    try:
        print(json.dumps(main(), ensure_ascii=False))
    except (OSError, ValueError, AttributeError) as error:
        print(f"[agy-work-modes] {type(error).__name__}", file=sys.stderr)
        print("{}")
