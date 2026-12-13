#!/usr/bin/env python3
"""Stdio MCP App server for AGY Work Modes."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
PLUGIN_DIR = SCRIPT_DIR.parent
DEFAULT_UI_HTML_PATH = PLUGIN_DIR / "ui" / "mcp_app.html"
APP_URI = "ui://agy-work-modes/app.html"
SERVER_VERSION = json.loads((PLUGIN_DIR / "plugin.json").read_bytes())["version"]
HOST_HAS_MODE_PANEL = False

sys.path.insert(0, str(SCRIPT_DIR))
import preferences
import switch_mode as sm  # noqa: E402

TOOLS = [
    {
        "name": "open_mode_switcher",
        "title": "工作模式",
        "description": "打开 Antigravity 工作模式切换面板（常规 / 高效 / 轻量化）。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "_meta": {
            "ui": {"resourceUri": APP_URI},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "工作模式"},
                    {"type": "global", "title": "工作模式"},
                ]
            },
        },
    },
    {
        "name": "app_get_mode_status",
        "title": "Get mode status",
        "description": "Read current working mode, plugin toggles, diagnostics, and active AGENTS.md preview.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "_meta": {
            "ui": {"visibility": ["app"]},
        },
    },
    {
        "name": "app_set_mode",
        "title": "Set mode",
        "description": "Switch working mode, update plugin sync toggle, or customize lite-mode disabled plugin list.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["normal", "efficient", "lite"]},
                "managePlugins": {"type": "boolean"},
                "preferences": preferences.SCHEMA,
                "litePlugins": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
            "additionalProperties": False,
        },
        "_meta": {
            "ui": {"visibility": ["app"]},
        },
    },
    {
        "name": "app_reset_lite_plugins",
        "title": "Reset lite plugins",
        "description": "Restore the default list of idle domain plugins paused in lite mode.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "_meta": {
            "ui": {"visibility": ["app"]},
        },
    },
]

RESOURCES = [
    {
        "uri": APP_URI,
        "name": "Antigravity 工作模式切换面板",
        "description": "Interactive switcher for Normal, Efficient, and Lite working modes.",
        "mimeType": "text/html;profile=mcp-app",
        "_meta": {
            "ui": {"prefersBorder": False},
        },
    }
]


def enrich_payload(payload: dict[str, Any]) -> dict[str, Any]:
    payload["installedPlugins"] = sm.list_installed_plugins()
    payload["serverVersion"] = SERVER_VERSION
    payload["preferences"] = preferences.load()
    payload["archiveDefault"] = str(sm.DATA_DIR / "exports")
    payload["lastHookError"] = sm.read_json(sm.DATA_DIR / ".hook_error.json", {})
    if payload["preferences"]["compactEnabled"]:
        try:
            import auto_compact
            payload["compactLast"] = auto_compact.last()
        except Exception as exc:
            preferences.report("compact", exc)
    payload["activeRulesPreview"] = sm.rules_text(payload["mode"])
    return payload


def handle_tool_call(name: str, arguments: Any) -> dict[str, Any]:
    if name != "open_mode_switcher" and not HOST_HAS_MODE_PANEL:
        return {
            "isError": True,
            "content": [{"type": "text", "text": "Open the panel in Antigravity Desktop to change modes."}],
        }
    if not isinstance(arguments, dict):
        return {
            "isError": True,
            "content": [{"type": "text", "text": "Invalid arguments: expected JSON object."}],
        }

    try:
        if name in ("open_mode_switcher", "app_get_mode_status"):
            state = sm.load_state()
            status = enrich_payload(sm.build_status_payload(state))
            return {
                "content": [
                    {
                        "type": "text",
                        "text": f"当前运行模式：{status['modeLabel']}（{status['mode']}）",
                    }
                ],
                "structuredContent": status,
            }

        if name == "app_set_mode":
            if set(arguments) == {"preferences"}:
                preferences.save(arguments["preferences"])
                return handle_tool_call("app_get_mode_status", {})
            allowed_keys = {"mode", "managePlugins", "litePlugins"}
            unknown = set(arguments.keys()) - allowed_keys
            if unknown:
                return {
                    "isError": True,
                    "content": [
                        {"type": "text", "text": f"Unsupported argument(s): {', '.join(sorted(unknown))}"}
                    ],
                }

            mode_arg = arguments.get("mode")
            if mode_arg is not None and (
                not isinstance(mode_arg, str) or mode_arg not in sm.VALID_MODES
            ):
                return {
                    "isError": True,
                    "content": [{"type": "text", "text": f"Unsupported mode: {mode_arg}"}],
                }

            manage_arg = arguments.get("managePlugins")
            if manage_arg is not None and not isinstance(manage_arg, bool):
                return {
                    "isError": True,
                    "content": [{"type": "text", "text": "managePlugins must be a boolean."}],
                }

            lite_arg = arguments.get("litePlugins")
            if lite_arg is not None and (
                not isinstance(lite_arg, list) or not all(isinstance(item, str) for item in lite_arg)
            ):
                return {
                    "isError": True,
                    "content": [{"type": "text", "text": "litePlugins must be an array of strings."}],
                }

            status = enrich_payload(
                sm.apply_update(
                    mode=mode_arg,
                    manage_plugins=manage_arg,
                    lite_plugins=lite_arg,
                )
            )
            return {
                "content": [
                    {
                        "type": "text",
                        "text": f"已切换为：{status['modeLabel']}（pluginSync={status['pluginSync']}）",
                    }
                ],
                "structuredContent": status,
            }

        if name == "app_reset_lite_plugins":
            status = enrich_payload(
                sm.apply_update(lite_plugins=list(sm.DEFAULT_LITE_PLUGINS))
            )
            return {
                "content": [{"type": "text", "text": "已恢复默认轻量化插件清单"}],
                "structuredContent": status,
            }

        return {
            "isError": True,
            "content": [{"type": "text", "text": f"Unknown tool: {name}"}],
        }
    except Exception as exc:
        return {
            "isError": True,
            "content": [{"type": "text", "text": f"Tool execution error: {exc}"}],
        }


def handle_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    global HOST_HAS_MODE_PANEL
    if msg.get("jsonrpc") != "2.0":
        req_id = msg.get("id")
        if req_id is None:
            return None
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32600, "message": "Invalid Request: jsonrpc must be '2.0'"},
        }

    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

    # Notifications have no id and expect no response.
    if req_id is None:
        return None

    if not isinstance(method, str) or not method:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32600, "message": "Invalid Request: missing method"},
        }

    try:
        if method == "initialize":
            capabilities = params.get("capabilities") or {}
            extensions = capabilities.get("extensions") or {}
            HOST_HAS_MODE_PANEL = (
                "io.modelcontextprotocol/ui" in extensions
                and "com.google.antigravity/ui" in extensions
            )
            client_version = params.get("protocolVersion") or "2025-11-25"
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": client_version,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                    },
                    "serverInfo": {
                        "name": "agy-work-modes",
                        "version": SERVER_VERSION,
                    },
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            tools = TOOLS if HOST_HAS_MODE_PANEL else TOOLS[:1]
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools}}

        if method == "tools/call":
            result = handle_tool_call(
                str(params.get("name") or ""),
                params.get("arguments") if "arguments" in params else {},
            )
            return {"jsonrpc": "2.0", "id": req_id, "result": result}

        if method == "resources/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": RESOURCES}}

        if method == "resources/templates/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"resourceTemplates": []}}

        if method == "resources/read":
            uri = str(params.get("uri") or "")
            if uri != APP_URI:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": f"Unknown resource URI: {uri}"},
                }
            html = DEFAULT_UI_HTML_PATH.read_text(encoding="utf-8")
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "contents": [
                        {
                            "uri": APP_URI,
                            "mimeType": "text/html;profile=mcp-app",
                            "text": html,
                            "_meta": {"ui": {"prefersBorder": False}},
                        }
                    ]
                },
            }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    except Exception as exc:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32603, "message": f"Internal error: {exc}"},
        }


def write_reply(reply: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            write_reply(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "Parse error"},
                }
            )
            continue

        if not isinstance(msg, dict):
            write_reply(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32600, "message": "Invalid Request"},
                }
            )
            continue

        reply = handle_message(msg)
        if reply is not None:
            try:
                write_reply(reply)
            except BrokenPipeError:
                return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
