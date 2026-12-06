"""Guard writes to Antigravity's shared config.json."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import tempfile
from pathlib import Path


class ConfigChanged(RuntimeError):
    """The config changed before we could commit an update."""


def read_snapshot(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def digest(snapshot: bytes | None) -> str | None:
    return hashlib.sha256(snapshot).hexdigest() if snapshot is not None else None


def _replace_windows(path: Path, replacement: Path, displaced: Path) -> None:
    from ctypes import wintypes

    replace_file = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
    replace_file.argtypes = (
        wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
        wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID,
    )
    replace_file.restype = wintypes.BOOL
    if not replace_file(str(path), str(replacement), str(displaced), 0, None, None):
        raise ctypes.WinError(ctypes.get_last_error())


def compare_replace(
    path: Path, expected: bytes | None, contents: bytes, displaced: Path,
) -> bytes | None:
    """Commit a current snapshot and, on Windows, capture exactly what it displaced."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".work-mode-config-", suffix=".tmp", dir=path.parent)
    staged = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        if read_snapshot(path) != expected:
            raise ConfigChanged
        if expected is None:
            try:
                os.link(staged, path)
            except FileExistsError as exc:
                raise ConfigChanged from exc
            return None
        if os.name == "nt":
            _replace_windows(path, staged, displaced)
            return displaced.read_bytes()
        os.replace(staged, path)
        return expected
    finally:
        staged.unlink(missing_ok=True)


_MISSING = object()


def _merge_changes(base, updated, onto):
    """Keep edits made after base while retaining independent values from onto."""
    if type(base) is type(updated) and base == updated:
        return onto
    if (isinstance(base, dict) and isinstance(updated, dict)
            and (isinstance(onto, dict) or onto is _MISSING)):
        merged = {} if onto is _MISSING else dict(onto)
        for key in base.keys() | updated.keys():
            value = _merge_changes(
                base.get(key, _MISSING), updated.get(key, _MISSING), onto.get(key, _MISSING)
            )
            if value is _MISSING:
                merged.pop(key, None)
            else:
                merged[key] = value
        return merged if merged or onto is not _MISSING else _MISSING
    return updated


def _restore_contents(attempted: bytes, current: bytes, displaced: bytes) -> bytes:
    if attempted == current:
        return displaced
    merged = _merge_changes(
        json.loads(attempted), json.loads(current), json.loads(displaced)
    )
    return (json.dumps(merged, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def restore_concurrent_write(path: Path, attempted: bytes, displaced: bytes, recovery: Path) -> None:
    """Undo a late conflicting replace without losing later independent edits."""
    completed_swaps = sorted(recovery.parent.glob(recovery.name + ".undo-*.bak"))
    for observed_path in completed_swaps:
        expected = observed_path.with_suffix(".expected").read_bytes()
        observed = observed_path.read_bytes()
        if observed == expected:
            return
        attempted = observed_path.with_suffix(".new").read_bytes()
        displaced = _restore_contents(expected, observed, attempted)

    prepared_swaps = list(recovery.parent.glob(recovery.name + ".undo-*.expected"))
    for attempt in range(len(prepared_swaps), len(prepared_swaps) + 3):
        current = read_snapshot(path)
        if current is None:
            raise ConfigChanged
        repaired = _restore_contents(attempted, current, displaced)
        if repaired == current:
            return
        observed_path = recovery.with_name(f"{recovery.name}.undo-{attempt:08d}.bak")
        # Record the inputs before replacing so reconciliation can resume after interruption.
        observed_path.with_suffix(".expected").write_bytes(current)
        observed_path.with_suffix(".new").write_bytes(repaired)
        try:
            observed = compare_replace(path, current, repaired, observed_path)
        except ConfigChanged:
            continue
        if observed == current:
            return
        if observed is None:
            raise ConfigChanged
        displaced = _restore_contents(current, observed, repaired)
        attempted = repaired
    raise ConfigChanged
