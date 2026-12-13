"""Dispatch each opted-in Stop feature independently; never delay the next prompt on error."""
import importlib
import json
import sys

import preferences


def run(event):
    options = preferences.load()
    for option, module, handler in (
        ("healthEnabled", "health_guard", "record_stop_event"),
        ("compactEnabled", "auto_compact", "on_stop"),
        ("archiveEnabled", "archive_chat", "on_stop"),
    ):
        if options[option]:
            try:
                getattr(importlib.import_module(module), handler)(event)
            except Exception as exc:
                preferences.report(module, exc)


if __name__ == "__main__":
    sys.stdin.reconfigure(encoding="utf-8")
    try:
        run(json.load(sys.stdin))
    except Exception as exc:
        preferences.report("stop", exc)
    print('{"decision":"allow"}')
