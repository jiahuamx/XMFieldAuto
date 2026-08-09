# -*- coding: utf-8 -*-
"""配置持久化：把界面上的设置存成 exe 同目录的 config.json，下次打开自动恢复。"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, fields, is_dataclass
from typing import Any, Dict

from .adb import app_dir
from .qxdm import QxdmConfig
from .runner import TaskConfig, CaseConfig

CONFIG_NAME = "config.json"


def config_path() -> str:
    return os.path.join(app_dir(), CONFIG_NAME)


def default_out_root() -> str:
    return os.path.join(app_dir(), "Results")


def load() -> Dict[str, Any]:
    p = config_path()
    if not os.path.isfile(p):
        return {}
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def save(task: TaskConfig, qxdm: QxdmConfig, extra: Dict[str, Any] | None = None) -> bool:
    data = {"task": asdict(task), "qxdm": asdict(qxdm), "extra": extra or {}}
    try:
        with open(config_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception:  # noqa: BLE001
        return False


def _fill(cls, data: Dict[str, Any]):
    obj = cls()
    if not isinstance(data, dict):
        return obj
    valid = {f.name for f in fields(cls)}
    for k, v in data.items():
        if k not in valid:
            continue
        # 特殊处理：cases 列表需要反序列化为 CaseConfig 对象
        if k == "cases" and isinstance(v, list):
            setattr(obj, k, [_fill(CaseConfig, c) for c in v if isinstance(c, dict)])
        else:
            setattr(obj, k, v)
    return obj


def restore() -> tuple[TaskConfig, QxdmConfig, Dict[str, Any]]:
    d = load()
    task = _fill(TaskConfig, d.get("task", {}))
    qxdm = _fill(QxdmConfig, d.get("qxdm", {}))
    if not task.out_root:
        task.out_root = default_out_root()
    if not qxdm.out_dir:
        qxdm.out_dir = default_out_root()
    return task, qxdm, d.get("extra", {})
