from __future__ import annotations

import json
import os
from pathlib import Path

# Los datos de akc viven en ~/.akc (o en $AKC_HOME): config.json, tasks/ y akc.log.
# El binario va en ~/.local/bin/akc (scripts/install.sh).
AKC_HOME = Path(os.environ.get("AKC_HOME") or (Path.home() / ".akc")).expanduser()
CONFIG_PATH = AKC_HOME / "config.json"
DEFAULT_TASKS_DIR = AKC_HOME / "tasks"
LOG_PATH = AKC_HOME / "akc.log"


def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def get_tasks_dir(override: str | Path | None = None) -> Path:
    """Resuelve la carpeta de tareas.

    Prioridad: --tasks-dir > AKC_TASKS_DIR > tasks_dir de ~/.akc/config.json >
    ~/.akc/tasks. Nunca se usa la carpeta de la TUI salvo que se configure.
    """
    if override:
        return Path(override).expanduser()
    value = os.environ.get("AKC_TASKS_DIR") or _read_json(CONFIG_PATH).get("tasks_dir")
    return Path(value).expanduser() if value else DEFAULT_TASKS_DIR


def save_tasks_dir(path: Path | None) -> None:
    """Persiste tasks_dir en la config de la CLI (None lo borra)."""
    data = _read_json(CONFIG_PATH)
    if path is None:
        data.pop("tasks_dir", None)
    else:
        data["tasks_dir"] = str(path)
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


def get_editor() -> str:
    """Editor para crear/editar: vim, salvo que AKC_EDITOR diga otra cosa."""
    return os.environ.get("AKC_EDITOR") or "vim"
