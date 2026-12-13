"""Public, opt-in feature settings stored outside the installation directory."""
import json
import re
import time
from pathlib import PureWindowsPath

import switch_mode as sm

DEFAULTS = dict(healthEnabled=True, offloadEnabled=True, delegateModel="",
                codexEnabled=False, compactEnabled=False, compactThreshold=240000,
                archiveEnabled=False, archiveDir="")
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {key: {"type": "boolean" if type(v) is bool else
                         "integer" if type(v) is int else "string"}
                   for key, v in DEFAULTS.items()},
}
SCHEMA["properties"]["compactThreshold"].update(minimum=10000, maximum=2000000)


def validate(values):
    if not isinstance(values, dict) or any(
        k not in DEFAULTS or type(v) is not type(DEFAULTS[k]) for k, v in values.items()
    ):
        raise ValueError("Invalid feature settings")
    data = {**DEFAULTS, **values}
    if not 10000 <= data["compactThreshold"] <= 2000000:
        raise ValueError("压缩阈值须为 10,000 到 2,000,000 的整数")
    if not re.fullmatch(r"[\w./:-]{0,80}", data["delegateModel"], flags=re.ASCII):
        raise ValueError("请使用有效的模型标识或留空")
    folder = data["archiveDir"].strip()
    if folder:
        path = PureWindowsPath(folder)
        if (not path.is_absolute() or not re.fullmatch("[a-zA-Z]:", path.drive)
                or len(path.parts) < 2 or ".." in path.parts or
                re.search(r'[\x00-\x1f<>:"|?*]', folder[2:])):
            raise ValueError("归档目录须为本机盘符下的绝对路径，留空使用默认目录")
    data["archiveDir"] = folder
    return data


def load():
    try:
        return validate(sm.read_json(sm.DATA_DIR / "preferences.json", {}))
    except ValueError:
        return DEFAULTS.copy()


def save(patch):
    validate(patch)
    with sm.file_lock():
        data = validate({**load(), **patch})
        sm.atomic_write_text(sm.DATA_DIR / "preferences.json", json.dumps(data, ensure_ascii=False))


def report(source, error):
    try:
        sm.atomic_write_text(sm.DATA_DIR / ".hook_error.json", json.dumps(
            dict(source=source, error=type(error).__name__, time=int(time.time()))))
    except OSError:
        pass
