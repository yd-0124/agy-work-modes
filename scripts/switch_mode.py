#!/usr/bin/env python3
"""Transactional Antigravity working-mode & plugin synchronization engine."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform
import re
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

import config_guard

if sys.version_info < (3, 10):
    raise SystemExit("AGY Work Modes requires Python 3.10 or newer.")

PLUGIN_DIR = Path(__file__).resolve().parent.parent
MODES_DIR = PLUGIN_DIR / "modes"
AGY_HOME = Path.home() / ".gemini"
DATA_DIR = Path(os.environ.get("PLUGIN_DATA") or AGY_HOME / "antigravity" / "plugin_data" / "agy-work-modes")
STATE_FILE = DATA_DIR / "mode_state.json"
LITE_PLUGINS_FILE = DATA_DIR / "lite_plugins.json"
LOCK_FILE = DATA_DIR / ".mode_lock"
PENDING_SYNC_FILE = DATA_DIR / ".plugin-sync.json"
CONFIG_FILE = AGY_HOME / "config" / "config.json"

CORE_PROTECTED_PLUGINS = frozenset({"agy-work-modes", "personal-preferences", "agy-powertools", "swarm"})
PLUGIN_ID_RE = re.compile(r"^[a-zA-Z0-9._-]+$")

DEFAULT_LITE_PLUGINS: list[str] = []

VALID_MODES = {
    "normal": ("常规模式", "mode_normal.md"),
    "efficient": ("高效模式", "mode_efficient.md"),
    "lite": ("轻量化模式", "mode_lite.md"),
}


@contextlib.contextmanager
def file_lock(lock_path: Path = LOCK_FILE, timeout: float = 5.0) -> Iterator[None]:
    """Cross-platform cooperative file lock to serialize concurrent state/config mutations."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "a+b")
    locked = False
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Lock acquisition timed out: {lock_path}")
                time.sleep(0.03)
        yield
    finally:
        if locked:
            try:
                if os.name == "nt":
                    import msvcrt

                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


def atomic_write_bytes(path: Path, contents: bytes) -> None:
    """Write the exact bytes via a temporary sibling file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}.{time.time_ns()}")
    try:
        with tmp.open("wb") as stream:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def atomic_write_text(path: Path, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def sanitize_plugin_list(raw_plugins: Any) -> list[str]:
    if not isinstance(raw_plugins, list):
        return list(DEFAULT_LITE_PLUGINS)
    cleaned = sorted(
        {
            str(p).strip()
            for p in raw_plugins
            if isinstance(p, str)
            and str(p).strip()
            and PLUGIN_ID_RE.fullmatch(str(p).strip())
            and str(p).strip() not in CORE_PROTECTED_PLUGINS
        }
    )
    return cleaned


def valid_state(data):
    if not isinstance(data, dict) or not isinstance(data.get("mode"), str) or data["mode"] not in VALID_MODES:
        return False
    saved = data.get("savedPluginStates")
    return (type(data.get("managePlugins")) is bool and isinstance(saved, dict)
            and all(PLUGIN_ID_RE.fullmatch(k) and k not in CORE_PROTECTED_PLUGINS
                    and (type(v) is bool or v == "__ABSENT__") for k, v in saved.items()))


def load_state() -> dict[str, Any]:
    backup = STATE_FILE.with_name(".mode_recovery.json")
    if not STATE_FILE.exists() and not backup.exists():
        return dict(mode="efficient", managePlugins=False, updatedAt="",
                    savedPluginStates={}, lastPluginSync={})
    state = read_json(STATE_FILE, None)
    other = read_json(backup, None)
    if not valid_state(state) or (valid_state(other) and other["savedPluginStates"]
                                  and not state["savedPluginStates"] and
                                  other.get("updatedAt") == state.get("updatedAt")):
        if not valid_state(other):
            raise ValueError("状态及备用记录不可用，已保留原文件并暂停切换")
        state = other
        state["lastPluginSync"] = {"code":"snapshot_recovered", "detail":"已从备用记录读取插件状态"}
    state.setdefault("updatedAt", "")
    state.setdefault("lastPluginSync", {})
    return state


def write_state(state: dict[str, Any]) -> None:
    if not valid_state(state):
        raise ValueError("Invalid plugin recovery data")
    text = json.dumps(state, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(STATE_FILE.with_name(".mode_recovery.json"), text)
    atomic_write_text(STATE_FILE, text)


def load_lite_plugins() -> list[str]:
    data = read_json(LITE_PLUGINS_FILE, {})
    if not isinstance(data, dict) or "plugins" not in data:
        return list(DEFAULT_LITE_PLUGINS)
    return sanitize_plugin_list(data.get("plugins"))


def save_lite_plugins(plugins: list[str]) -> list[str]:
    cleaned = sanitize_plugin_list(plugins)
    meta = read_json(LITE_PLUGINS_FILE, {})
    if not isinstance(meta, dict):
        meta = {}
    meta.setdefault(
        "description",
        "选择进入轻量化模式时暂关的插件。",
    )
    meta["plugins"] = cleaned
    atomic_write_text(
        LITE_PLUGINS_FILE,
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
    )
    return cleaned


def rules_text(mode: str) -> str:
    base_text = (MODES_DIR / "base_safety.md").read_text(encoding="utf-8").strip()
    _, mode_filename = VALID_MODES[mode]
    mode_text = (MODES_DIR / mode_filename).read_text(encoding="utf-8").strip()
    import preferences
    options = preferences.load()
    if mode != "normal" and options["offloadEnabled"]:
        limit = 5 if mode == "efficient" else 2
        mode_text += (
            "\n\nFor independent high-volume research, batch visual reviews and large file analysis, "
            "use available subagents when appropriate and permitted. Keep small tasks and decisions that "
            "depend on the user's intent in the main conversation. Define scope and evidence first. "
            f"Use up to {limit} concurrent workers within host limits, no recursive delegation. "
            "Prefer a lightweight capable model for routine extraction, a vision-capable model for images "
            "and a model up to the parent's tier for complex work. Request concise findings with paths, "
            "line or page references and uncertainties. Verify material claims and integrate results yourself. "
            "Honor requests to read directly. If delegation is unavailable, use bounded slices or local summaries."
        )
        if options["delegateModel"]:
            mode_text += " Preferred model when available and suitable: " + options["delegateModel"] + "."
    if mode != "normal" and options["codexEnabled"]:
        mode_text += ("\nIf separately authorized by the user and already available, Codex may assist with "
                      "independent subtasks. Share only the required scope and verify its results.")
    return f"{base_text}\n\n{mode_text}\n"


def list_installed_plugins() -> list[str]:
    root = CONFIG_FILE.parent / "plugins"
    if not root.is_dir():
        return []
    return sanitize_plugin_list([
        folder.name for folder in root.iterdir() if folder.is_dir() and (
            (folder / "plugin.json").is_file()
            or (folder / ".antigravity-plugin" / "plugin.json").is_file()
        )
    ])


def _restore_plugin_entry(plugins_map: dict[str, Any], pid: str, orig: Any) -> bool:
    entry = plugins_map.get(pid)
    if not isinstance(entry, dict) or entry.get("enabled") is not False:
        # A manual enable or uninstall after our write belongs to the user.
        return False
    if orig == "__ABSENT__":
        del entry["enabled"]
        if not entry:
            del plugins_map[pid]
        return True
    desired = bool(orig)
    if entry.get("enabled") is not desired:
        entry["enabled"] = desired
        return True
    return False


def sync_files(token: str) -> tuple[Path, Path]:
    if not re.fullmatch(r"[0-9a-f]{32}", token):
        raise ValueError("插件恢复记录标识无效")
    stem = f".config.json.work-mode-{token}"
    return CONFIG_FILE.with_name(stem + ".new"), CONFIG_FILE.with_name(stem + ".bak")


def clear_pending_sync(token: str) -> None:
    # The mode state has already been committed. Remove the journal first.
    PENDING_SYNC_FILE.unlink(missing_ok=True)
    proposal, displaced = sync_files(token)
    for path in (proposal, displaced, *displaced.parent.glob(displaced.name + ".*")):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def recover_pending_sync(state: dict[str, Any]) -> None:
    if not PENDING_SYNC_FILE.exists():
        return
    pending = json.loads(PENDING_SYNC_FILE.read_text(encoding="utf-8"))
    proposal, displaced_path = sync_files(pending["token"])
    current = config_guard.read_snapshot(CONFIG_FILE)
    current_hash = config_guard.digest(current)
    displaced = config_guard.read_snapshot(displaced_path)
    before_hash = pending["beforeHash"]
    if displaced is not None and config_guard.digest(displaced) != before_hash:
        config_guard.restore_concurrent_write(
            CONFIG_FILE, proposal.read_bytes(), displaced, displaced_path
        )
        state["lastPluginSync"] = {
            "code": "config_conflict",
            "detail": "已保留并发修改，未完成的插件联动已撤回",
        }
    elif (displaced is not None and current is not None) or (
        (os.name != "nt" or before_hash is None) and current_hash == pending["afterHash"]
    ):
        state["savedPluginStates"] = pending["savedAfter"]
        state["lastPluginSync"] = {}
    elif current_hash != before_hash and not (
        os.name == "nt" and before_hash is not None and displaced is None
    ):
        raise RuntimeError("无法确认上次插件配置写入结果，恢复记录已保留")
    else:
        state["lastPluginSync"] = {
            "code": "config_conflict",
            "detail": "上次插件联动在写入前中断，可再次选择模式重试",
        }
    state.update(pending.get("requestedMode", {}))
    write_state(state)
    clear_pending_sync(pending["token"])


def sync_plugins(
    target_mode: str,
    manage_plugins: bool,
    state: dict[str, Any],
) -> tuple[str, int, str, str | None]:
    """Disable or restore domain plugins, journaling recovery data before config writes.

    Returns (status_code, affected_count, detail, journal_to_clear_after_state_commit).
    """
    installed = set(list_installed_plugins()) if target_mode == "lite" and manage_plugins else set()
    lite_plugins = [name for name in load_lite_plugins() if name in installed]
    lite_set = set(lite_plugins)
    working_saved: dict[str, Any] = dict(state.get("savedPluginStates") or {})
    should_disable = target_mode == "lite" and manage_plugins

    if not should_disable and not working_saved:
        return ("unchanged", 0, "", None)

    try:
        snapshot = config_guard.read_snapshot(CONFIG_FILE)
        if snapshot is not None:
            raw = snapshot.decode("utf-8-sig")
            cfg = json.loads(raw) if raw.strip() else {}
            if not isinstance(cfg, dict):
                return ("config_invalid", 0, "config.json 根节点不是有效的 JSON 对象", None)
        elif should_disable:
            cfg = {}
        else:
            return ("config_missing", 0, "未找到 config.json，恢复记录已保留", None)
    except PermissionError:
        return ("skipped_permission", 0, "当前进程无权访问 ~/.gemini/config/config.json", None)
    except Exception as exc:
        return (f"read_error:{type(exc).__name__}", 0, f"读取 config.json 失败：{exc}", None)

    plugins_map = cfg.setdefault("plugins", {})
    if not isinstance(plugins_map, dict):
        return ("config_invalid_plugins", 0, "config.json 中的 plugins 字段格式无效", None)

    changed_count = 0
    restored_removed = 0

    if should_disable:
        # 1. Diff-restore any plugin that was removed from lite_plugins while already in lite mode.
        for pid in list(working_saved.keys()):
            if pid not in lite_set:
                if _restore_plugin_entry(plugins_map, pid, working_saved[pid]):
                    changed_count += 1
                    restored_removed += 1
                del working_saved[pid]

        # 2. Disable all plugins currently listed in lite_plugins.
        for pid in lite_plugins:
            entry = plugins_map.get(pid)
            if pid not in working_saved:
                if isinstance(entry, dict) and "enabled" in entry:
                    working_saved[pid] = bool(entry["enabled"])
                else:
                    working_saved[pid] = "__ABSENT__"
            if not isinstance(entry, dict):
                entry = {}
                plugins_map[pid] = entry
            if entry.get("enabled") is not False:
                entry["enabled"] = False
                changed_count += 1
        action = "disabled"
    else:
        for pid, orig in working_saved.items():
            if _restore_plugin_entry(plugins_map, pid, orig):
                changed_count += 1
        working_saved = {}
        action = "restored"

    token = None
    if changed_count > 0:
        token = uuid.uuid4().hex
        proposal, displaced_path = sync_files(token)
        contents = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
        replacement = contents.encode("utf-8")
        pending = {
            "token": token,
            "beforeHash": config_guard.digest(snapshot),
            "afterHash": config_guard.digest(replacement),
            "savedAfter": working_saved,
            "requestedMode": {key: state[key] for key in ("mode", "managePlugins", "updatedAt")},
        }
        try:
            # Keep the recovery snapshot durable before any plugin is disabled.
            atomic_write_text(PENDING_SYNC_FILE, json.dumps(pending, ensure_ascii=False) + "\n")
            atomic_write_bytes(proposal, replacement)
            if snapshot is not None:
                orig_backup = CONFIG_FILE.with_name("config.json.agy-work-modes.orig.bak")
                if not orig_backup.exists():
                    with orig_backup.open("xb") as stream:
                        stream.write(snapshot)
                last_backup = CONFIG_FILE.with_name("config.json.agy-work-modes.last.bak")
                atomic_write_bytes(last_backup, snapshot)
            displaced = config_guard.compare_replace(CONFIG_FILE, snapshot, replacement, displaced_path)
        except config_guard.ConfigChanged:
            return ("config_conflict", 0, "AGY 配置已被其他进程修改，本次联动已跳过", token)
        except OSError as exc:
            if displaced_path.exists() or (
                PENDING_SYNC_FILE.exists() and snapshot is None and CONFIG_FILE.exists()
            ):
                return ("recovery_pending", 0, "配置已进入提交，恢复记录已保留", None)
            if isinstance(exc, PermissionError):
                return ("skipped_permission", 0, "当前进程无权保存插件联动配置", token)
            return (f"write_error:{type(exc).__name__}", 0, f"写入 config.json 失败：{exc}", token)
        if displaced != snapshot:
            try:
                config_guard.restore_concurrent_write(CONFIG_FILE, replacement, displaced, displaced_path)
            except (OSError, ValueError, config_guard.ConfigChanged):
                return ("recovery_pending", 0, "配置写入冲突尚待恢复，恢复快照已保留", None)
            return ("config_conflict", 0, "已保留 AGY 的并发修改，本次联动已撤回", token)

    # The caller clears the journal only after savedPluginStates is on disk.
    state["savedPluginStates"] = working_saved
    if should_disable:
        detail = f"已同步停用 {len(lite_plugins)} 个插件" + (
            f"（并恢复了移出清单的 {restored_removed} 个插件）" if restored_removed > 0 else ""
        )
        return (action, len(lite_plugins), detail, token)
    return (action, changed_count, "", token)


def collect_diagnostics() -> dict[str, Any]:
    config_exists: bool | None = None
    config_writable = False
    orig_backup_exists: bool | None = None
    config_note = ""
    try:
        config_exists = CONFIG_FILE.exists()
        if config_exists:
            CONFIG_FILE.read_text(encoding="utf-8")
            config_writable = os.access(CONFIG_FILE, os.W_OK)
        else:
            config_writable = CONFIG_FILE.parent.exists() and os.access(CONFIG_FILE.parent, os.W_OK)
        orig_backup_exists = CONFIG_FILE.with_name("config.json.agy-work-modes.orig.bak").exists()
    except PermissionError:
        config_writable = False
        config_note = "受权限限制无法访问 config.json"
    except Exception as exc:
        config_writable = False
        config_note = str(exc)

    return {
        "pythonVersion": platform.python_version(),
        "configExists": config_exists,
        "configWritable": config_writable,
        "origBackupExists": orig_backup_exists,
        "configNote": config_note,
        "hookExists": (PLUGIN_DIR / "scripts" / "mode_sync_hook.py").exists(),
    }


def build_status_payload(
    state: dict[str, Any],
    plugin_sync: str | None = None,
    plugin_count: int = 0,
    plugin_error: str = "",
) -> dict[str, Any]:
    mode = state["mode"]
    label, _ = VALID_MODES[mode]
    if plugin_sync is None:
        if PENDING_SYNC_FILE.exists():
            plugin_sync = "recovery_pending"
            plugin_error = "上次插件联动未完成，再次选择模式时会先恢复"
        else:
            last_sync = state.get("lastPluginSync") or {}
            plugin_sync = last_sync.get("code") or "idle"
            plugin_error = last_sync.get("detail") or ""
    return {
        "ok": True,
        "mode": mode,
        "modeLabel": label,
        "managePlugins": state["managePlugins"],
        "updatedAt": state["updatedAt"],
        "litePlugins": load_lite_plugins(),
        "defaultLitePlugins": list(DEFAULT_LITE_PLUGINS),
        "disabledSavedCount": len(state.get("savedPluginStates") or {}),
        "pluginSync": plugin_sync,
        "pluginCount": plugin_count,
        "pluginError": plugin_error,
        "diagnostics": collect_diagnostics(),
    }


def apply_update(
    mode: str | None = None,
    manage_plugins: bool | None = None,
    lite_plugins: list[str] | None = None,
) -> dict[str, Any]:
    """Locked transactional entry point shared by CLI and MCP server."""
    with file_lock():
        state = load_state()
        recover_pending_sync(state)
        target_mode = mode if mode is not None else state["mode"]
        if target_mode not in VALID_MODES:
            raise ValueError(f"Unsupported mode: {target_mode}")
        if lite_plugins is not None:
            save_lite_plugins(lite_plugins)

        target_manage = (
            bool(manage_plugins) if manage_plugins is not None else bool(state["managePlugins"])
        )

        state["mode"] = target_mode
        state["managePlugins"] = target_manage
        state["updatedAt"] = datetime.now().astimezone().isoformat(timespec="seconds")

        plugin_sync, plugin_count, plugin_detail, completed_token = sync_plugins(
            target_mode, target_manage, state
        )
        state["lastPluginSync"] = (
            {} if plugin_sync in {"unchanged", "disabled", "restored"}
            else {"code": plugin_sync, "detail": plugin_detail}
        )
        write_state(state)
        if completed_token is not None:
            clear_pending_sync(completed_token)
        return build_status_payload(
            state,
            plugin_sync=plugin_sync,
            plugin_count=plugin_count,
            plugin_error=plugin_detail,
        )


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(description="Switch AGY Work Modes profiles.")
    parser.add_argument("--mode", choices=list(VALID_MODES.keys()), help="Target mode")
    parser.add_argument(
        "--manage-plugins",
        choices=["true", "false"],
        help="Whether lite mode disables idle domain plugins",
    )
    parser.add_argument("--status", action="store_true", help="Print current status JSON")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--restore", action="store_true", help="Restore paused plugins before uninstall")
    args = parser.parse_args()

    if args.restore:
        if args.mode or args.manage_plugins is not None or args.status:
            parser.error("--restore cannot be combined with mode, status or plugin settings")
        payload = apply_update(mode="normal", manage_plugins=False)
        print(json.dumps(payload, ensure_ascii=False))
        return int(
            payload["disabledSavedCount"] != 0
            or PENDING_SYNC_FILE.exists()
            or payload["pluginSync"] not in {"restored", "unchanged"}
        )

    if args.status and not args.mode and args.manage_plugins is None:
        state = load_state()
        payload = build_status_payload(state)
        print(json.dumps(payload, ensure_ascii=False))
        return 0

    manage_flag = (
        args.manage_plugins == "true" if args.manage_plugins is not None else None
    )
    payload = apply_update(mode=args.mode, manage_plugins=manage_flag)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(f"{payload['modeLabel']} ({payload['mode']}) | plugins={payload['pluginSync']}:{payload['pluginCount']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
