from __future__ import annotations

import json
import os
from pathlib import Path

# Todo lo de akc vive en ~/.akc (o en $AKC_HOME): bin/akc, config.json y tasks/.
AKC_HOME = Path(os.environ.get("AKC_HOME") or (Path.home() / ".akc")).expanduser()
CONFIG_PATH = AKC_HOME / "config.json"
DEFAULT_TASKS_DIR = AKC_HOME / "tasks"
# Config de la app TUI original: si apunta a una carpeta, se reutiliza para que
# la CLI y la TUI compartan el mismo tablero.
TUI_CONFIG_PATH = Path.home() / ".config" / "kanban-tui" / "config.json"
# Carpeta por defecto del binario de la TUI instalado con su install.sh.
TUI_DEFAULT_TASKS_DIR = Path.home() / ".local" / "bin" / "KanbanTasks"


def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def get_tasks_dir(override: str | Path | None = None) -> Path:
    """Resuelve la carpeta de tareas.

    Prioridad: --tasks-dir > AKC_TASKS_DIR > KANBAN_TUI_TASKS_DIR >
    ~/.akc/config.json > ~/.config/kanban-tui/config.json >
    ~/.local/bin/KanbanTasks (si la TUI ya la creó) > ~/.akc/tasks.
    """
    if override:
        return Path(override).expanduser()
    for var in ("AKC_TASKS_DIR", "KANBAN_TUI_TASKS_DIR"):
        value = os.environ.get(var)
        if value:
            return Path(value).expanduser()
    for cfg in (CONFIG_PATH, TUI_CONFIG_PATH):
        configured = _read_json(cfg).get("tasks_dir")
        if configured:
            return Path(configured).expanduser()
    if TUI_DEFAULT_TASKS_DIR.is_dir():
        return TUI_DEFAULT_TASKS_DIR
    return DEFAULT_TASKS_DIR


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
