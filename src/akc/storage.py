from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from .models import Task

logger = logging.getLogger(__name__)
_reported: set[Path] = set()  # archivos rotos ya apuntados en el log


class DataError(Exception):
    """Un archivo del tablero (objectives.json, recurring.json) está roto.
    No se sobrescribe: mejor parar que perder datos."""


def load_json_list(path: Path) -> list:
    """Lee una lista JSON; si el archivo está roto lanza DataError (y lo
    apunta en el log) en vez de devolver [] y acabar machacándolo."""
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            raise ValueError("no es una lista")
        return data
    except Exception as exc:
        logger.exception("no se pudo leer %s", path)
        raise DataError(f"no se puede leer {path} ({exc}); arréglalo a mano, "
                        "no se ha tocado") from exc


def save_json_list(path: Path, items: list) -> None:
    write_atomic(path, json.dumps(items, indent=2, ensure_ascii=False))
    logger.info("guardado %s", path.name)


def ensure_tasks_dir(tasks_dir: Path) -> Path:
    tasks_dir.mkdir(parents=True, exist_ok=True)
    return tasks_dir


def load_all_tasks(tasks_dir: Path, broken: list[Path] | None = None) -> list[Task]:
    """Carga todas las tareas. Un archivo que no se puede leer no tumba nada:
    se salta, se apunta en el log y, si se pasa `broken`, se añade ahí."""
    tasks: list[Task] = []
    for path in sorted(tasks_dir.glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
            tasks.append(Task.from_markdown(text, path=path))
        except Exception:
            if path not in _reported:
                _reported.add(path)
                logger.exception("no se pudo cargar la tarea %s", path)
            if broken is not None:
                broken.append(path)
    return tasks


def write_atomic(path: Path, text: str) -> None:
    """Escribe en un temporal y lo renombra: si algo falla a medias, el
    archivo anterior sigue intacto."""
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def save_task(tasks_dir: Path, task: Task) -> Task:
    if task.path is None:
        task.path = tasks_dir / task.filename()
    write_atomic(task.path, task.to_markdown())
    logger.info("guardada %s (%s) en %s", task.id, task.status.value, task.path.name)
    return task


def migrate_missing_objectives(tasks_dir: Path, tasks: list[Task], default_objective: str) -> None:
    """Assign the default objective to any pre-existing task that has none
    (including old Expedite tasks from before the dedicated Urgencias lane
    was removed — every task needs an objective/lane now)."""
    for task in tasks:
        if not task.objective:
            task.objective = default_objective
            save_task(tasks_dir, task)
