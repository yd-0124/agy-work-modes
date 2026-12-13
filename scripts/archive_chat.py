"""Archive public Antigravity dialogue on an opted-in Stop event."""
import hashlib
import json
import re
from pathlib import Path

import preferences
import switch_mode as sm


SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,128}", re.ASCII)
REQUEST = re.compile(r"<USER_REQUEST>(.*?)</USER_REQUEST>", re.I | re.S)
METADATA = re.compile(r"<(ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|SYSTEM_MESSAGE)\b[^>]*>.*?(?:</\1>|\Z)", re.I | re.S)
PRIVATE = re.compile(r"<(?:think|thinking|analysis|tool_call|tool_result|system_message)(?:\s|>)", re.I)
INDEX_HEADER = "<!-- AGY Work Modes archive index v1 -->"


def _source(event):
    cid = event.get("conversationId")
    if not isinstance(cid, str) or not SESSION_ID.fullmatch(cid) or Path(cid).is_reserved():
        return None
    if any(event.get(k) for k in ("isSubagent", "isSubAgent", "parentConversationId", "parentAgentId")):
        return None
    brain = (sm.AGY_HOME / "antigravity" / "brain").resolve()
    expected = brain / cid / ".system_generated" / "logs" / "transcript.jsonl"
    supplied = event.get("transcriptPath")
    if supplied and (not isinstance(supplied, str) or Path(supplied) != expected):
        return None
    if expected.resolve() != expected or not expected.is_file():
        return None
    return cid, expected


def _public(row):
    if not isinstance(row, dict) or row.get("channel") not in (None, "final", "commentary"):
        return None
    content = row.get("content")
    if not isinstance(content, str):
        return None
    if row.get("type") == "USER_INPUT" and row.get("source") == "USER_EXPLICIT":
        content = METADATA.sub("", content)
        match = REQUEST.search(content)
        if match:
            content = match.group(1)
        elif "<USER_REQUEST>" in content.upper():
            return None
        role = "鐢ㄦ埛"
    elif row.get("type") == "PLANNER_RESPONSE" and row.get("status") == "DONE":
        if PRIVATE.search(content) or row.get("isInternal") or row.get("isThinking"):
            return None
        role = "鍔╂墜"
    else:
        return None
    content = content.strip()
    return (role, content) if content else None


def _stamp(path):
    stat = path.stat()
    return [stat.st_ino, stat.st_size, stat.st_mtime_ns]


def _signature(stream, offset):
    stream.seek(0)
    head = stream.read(min(4096, offset))
    stream.seek(max(0, offset - 4096))
    return hashlib.sha256(head + stream.read(min(4096, offset))).hexdigest()


def _read_updates(stream, offset):
    stream.seek(offset)
    rows = []
    cacheable = True
    for line in stream:
        terminated = line.endswith(b"\n")
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError):
            if not terminated:
                break
        else:
            if isinstance(row, dict) and row.get("type") in ("PLANNER_RESPONSE", "USER_INPUT"):
                rows.append(row)
        offset += len(line)
        cacheable = terminated
    return rows, offset, cacheable


def _complete_rows(rows, full):
    wanted = {r.get("step_index") for r in rows if type(r.get("step_index")) is int
              and "content" in (r.get("truncated_fields") or [])}
    if not wanted:
        return True
    if full.resolve() != full or not full.is_file():
        return False
    found = {}
    with full.open("rb") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if isinstance(row, dict) and type(row.get("step_index")) is int and row["step_index"] in wanted:
                found[(row.get("type"), row["step_index"])] = row
    complete = True
    for i, compact in enumerate(rows):
        if "content" in (compact.get("truncated_fields") or []):
            row = found.get((compact.get("type"), compact.get("step_index")))
            if row and _public(row):
                # Use only the text field from a matching complete public record.
                rows[i] = {**compact, "content": row["content"]}
            else:
                complete = False
    return complete


def _archive_header(cid):
    return f"<!-- AGY Work Modes conversation {cid} -->"


def _head(path):
    with path.open("r", encoding="utf-8", errors="replace") as stream:
        return stream.readline(256).rstrip("\r\n")


def _index(folder):
    index = folder / "INDEX.md"
    entries = []
    for path in folder.glob("conversation-*.md"):
        cid = path.stem[len("conversation-"):]
        if (SESSION_ID.fullmatch(cid) and path.resolve() == path and path.is_file()
                and _head(path) == _archive_header(cid)):
            entries.append((path.stat().st_mtime_ns, cid, path.name))
    links = [f"- [{cid}](./{name})" for _, cid, name in sorted(entries, reverse=True)]
    text = "\n".join([INDEX_HEADER, "# 浼氳瘽褰掓。", "", *links, ""])
    if not index.exists() or index.read_text(encoding="utf-8") != text:
        sm.atomic_write_text(index, text)


def _export(cid, source, folder, state):
    output = folder / f"conversation-{cid}.md"
    cache = state / f"{cid}.json"
    for path in (output, cache, folder / "INDEX.md"):
        if path.resolve() != path:
            raise ValueError("Archive entry resolves outside its designated path")
    index = folder / "INDEX.md"
    if index.exists() and _head(index) != INDEX_HEADER:
        raise ValueError("Archive folder already contains an unrelated INDEX.md")
    if output.exists() and _head(output) != _archive_header(cid):
        raise ValueError("Unrelated file occupies the conversation archive path")
    saved = sm.read_json(cache, {})
    before = _stamp(source)
    with source.open("rb") as stream:
        offset = saved.get("offset") if isinstance(saved, dict) else None
        resume = (type(offset) is int and 0 < offset <= before[1] and output.exists()
                  and saved.get("output") == _stamp(output) and saved.get("inode") == before[0]
                  and type(saved.get("length")) is int
                  and (saved.get("source") == before or before[1] > saved["length"])
                  and _signature(stream, offset) == saved.get("signature"))
        rows, offset, cacheable = _read_updates(stream, offset if resume else 0)
        full_ready = _complete_rows(rows, source.with_name("transcript_full.jsonl"))
        signature = _signature(stream, offset)
    if _stamp(source) != before:
        return
    parts = []
    started = bool(resume)
    for row in rows:
        message = _public(row)
        if message and (started or message[0] == "鐢ㄦ埛"):
            role, content = message
            started = True
            parts.append(f"\n## {role}\n\n{content}\n")
    if not started:
        return
    if parts or not resume:
        header = output.read_text(encoding="utf-8") if resume else f"{_archive_header(cid)}\n# 浼氳瘽 {cid}\n"
        sm.atomic_write_text(output, header + "".join(parts))
    _index(folder)
    if cacheable and full_ready and offset:
        data = dict(offset=offset, inode=before[0], length=before[1], source=before,
                    signature=signature, output=_stamp(output))
        if data != saved:
            sm.atomic_write_text(cache, json.dumps(data))


def on_stop(payload):
    settings = preferences.load()
    if settings.get("archiveEnabled") is not True or not isinstance(payload, dict):
        return
    source = _source(payload)
    if not source:
        return
    raw = settings.get("archiveDir", "")
    folder = Path(raw) if raw else sm.DATA_DIR / "exports"
    if (not folder.is_absolute() or folder == Path(folder.anchor) or ".." in folder.parts
            or str(folder).startswith(("\\\\", "//")) or folder.resolve() != folder):
        raise ValueError("Archive directory must be an absolute local directory")
    state = folder / ".archive-state"
    lock = state / "archive.lock"
    if lock.resolve() != lock:
        raise ValueError("Archive lock resolves outside its designated path")
    with sm.file_lock(lock, timeout=4):
        _export(*source, folder, state)
