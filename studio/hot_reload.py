"""Перечитать модуль студии, только если его файл изменился с прошлого раза."""

from __future__ import annotations

import importlib
from pathlib import Path
from types import ModuleType

_MTIME: dict[str, int] = {}


def reload_if_changed(module: ModuleType) -> ModuleType:
    file = getattr(module, "__file__", None)
    if not file:
        return module
    try:
        mtime = Path(file).stat().st_mtime_ns
    except OSError:
        return module
    seen = _MTIME.get(module.__name__)
    if seen is None:
        _MTIME[module.__name__] = mtime
        return module
    if seen == mtime:
        return module
    importlib.reload(module)
    new_file = getattr(module, "__file__", file)
    try:
        _MTIME[module.__name__] = Path(new_file).stat().st_mtime_ns
    except OSError:
        _MTIME[module.__name__] = mtime
    return module
