"""El tablero sin interfaz: carga, carriles por objetivo, orden de los paneles
y reglas (WIP, bloqueos, cambios de columna).

Es un port directo de la lógica de `KanbanApp` de la TUI (`_sort_for_panels`,
`_panel_tasks`, `_cannot_start_reason`, `_commit_task`, `start_planned_tasks`,
...). El orden de Refinar, Próximo bache y Trabajar es la base del programa:
no cambiar `sort_for_panels` sin cambiarlo también en la TUI.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from . import objectives, storage, wip_rules
from .models import Status, Task
from .objectives import Objective

logger = logging.getLogger(__name__)

STATUS_ORDER = [Status.BACKLOG, Status.REFINED, Status.DOING, Status.DONE]


def is_numeric_id(value: str) -> bool:
    return value.isdigit() and (value == "0" or not value.startswith("0"))


# Ids de tarea: una letra y de 1 a 3 cifras sin ceros a la izquierda.
# 26 letras × 999 números = 25 974 ids.
TASK_ID_RE = re.compile(r"[a-z][1-9][0-9]{0,2}")
MAX_TASK_SEQ = 26 * 999


def is_task_id(value: str) -> bool:
    return bool(TASK_ID_RE.fullmatch(value))


def task_seq(task_id: str) -> int:
    """a1 → 1, a999 → 999, b1 → 1000…"""
    return (ord(task_id[0]) - ord("a")) * 999 + int(task_id[1:])


def task_id_from_seq(seq: int) -> str:
    if not 1 <= seq <= MAX_TASK_SEQ:
        raise ValueError(f"no free task ids left (maximum {MAX_TASK_SEQ})")
    letter, number = divmod(seq - 1, 999)
    return f"{chr(ord('a') + letter)}{number + 1}"


class TaskNotFound(Exception):
    pass


class AmbiguousTask(Exception):
    pass


@dataclass
class Lane:
    """Un carril del tablero: un objetivo visible (activo o apagado)."""

    objective: Objective
    tasks: list[Task] = field(default_factory=list)
    last_done: date | None = None

    @property
    def name(self) -> str:
        return self.objective.name

    @property
    def priority(self) -> int:
        return self.objective.priority

    @property
    def is_paused(self) -> bool:
        return self.objective.is_paused

    @property
    def rot(self) -> float:
        """Podredumbre del objetivo (ver `objective_rot`); 0 si está apagado."""
        if self.is_paused:
            return 0.0
        return wip_rules.objective_rot(
            self.priority or 0, self.last_done, self.objective.created_at
        )

    def count(self, status: Status) -> int:
        return sum(1 for t in self.tasks if t.status == status)


class Board:
    def __init__(self, tasks_dir: Path) -> None:
        self.tasks_dir = tasks_dir
        storage.ensure_tasks_dir(tasks_dir)
        self._migrate_task_objectives()
        self.renumbered = self._migrate_ids()
        self.renumbered_objectives = self._migrate_objective_ids()
        self.reload()

    # ── carga ────────────────────────────────────────────────────────────

    def _migrate_ids(self) -> int:
        """Ids de tarea fáciles de teclear: una letra y hasta 3 cifras
        (a1…a999, b1…b999, … z999). Toda tarea sin un id así (las antiguas
        con número, o las que cree la TUI) recibe uno: los números antiguos
        se convierten tal cual (12 → a12, 1000 → b1) y el resto toma el
        siguiente libre, por orden de creación. Se actualizan los
        `blocked_by`. El archivo no se renombra. Devuelve cuántas cambiaron."""
        tasks = sorted(storage.load_all_tasks(self.tasks_dir), key=lambda t: (t.created_at, t.id))
        seen: set[str] = set()
        legacy: list[Task] = []
        for t in tasks:
            if is_task_id(t.id) and t.id not in seen:
                seen.add(t.id)
            else:
                legacy.append(t)
        if not legacy:
            return 0
        mapping: dict[str, str] = {}
        rest: list[Task] = []
        for t in legacy:  # primero los números antiguos, que conservan su número
            new = (task_id_from_seq(int(t.id)) if is_numeric_id(t.id)
                   and 0 < int(t.id) <= MAX_TASK_SEQ else None)
            if new and new not in seen:
                mapping.setdefault(t.id, new)
                t.id = new
                seen.add(new)
            else:
                rest.append(t)
        next_seq = max((task_seq(i) for i in seen), default=0) + 1
        for t in rest:
            new = task_id_from_seq(next_seq)
            next_seq += 1
            mapping.setdefault(t.id, new)
            t.id = new
        changed = {id(t): t for t in legacy}
        for t in tasks:
            if t.blocked_by in mapping:
                t.blocked_by = mapping[t.blocked_by]
                changed[id(t)] = t
        for t in changed.values():
            storage.save_task(self.tasks_dir, t)
        return len(legacy)

    def _migrate_objective_ids(self) -> int:
        """Igual que las tareas: todo objetivo sin id numérico (o repetido)
        recibe el siguiente número, por orden de creación. Las tareas apuntan
        al objetivo por nombre, así que no hay que tocar nada más."""
        objs = self.all_objectives()
        seen: set[str] = set()
        pending: list[Objective] = []
        for o in sorted(objs, key=lambda o: o.created_at):
            if is_numeric_id(o.id) and o.id not in seen:
                seen.add(o.id)
            else:
                pending.append(o)
        if not pending:
            return 0
        next_id = max((int(i) for i in seen), default=0) + 1
        for o in pending:
            o.id = str(next_id)
            next_id += 1
        objectives.save_objectives(self.tasks_dir, objs)
        return len(pending)

    def next_task_id(self) -> str:
        seq = max((task_seq(t.id) for t in self.all_tasks if is_task_id(t.id)), default=0) + 1
        return task_id_from_seq(seq)

    def _migrate_task_objectives(self) -> None:
        """Las tareas sin objetivo van al primer objetivo activo. No se crea
        ningún objetivo por defecto: si no hay ninguno, se quedan como están."""
        active = self.active_objectives()
        if active:
            storage.migrate_missing_objectives(
                self.tasks_dir, storage.load_all_tasks(self.tasks_dir), active[0].name
            )

    def reload(self) -> None:
        # Las tareas que no se pueden leer se saltan (y van al log); la CLI
        # avisa de cuáles son.
        self.broken: list[Path] = []
        self.all_tasks = storage.load_all_tasks(self.tasks_dir, self.broken)
        tasks = [t for t in self.all_tasks if not t.archived]
        # Tareas archivadas ya hechas: siguen contando para la podredumbre.
        self.archived_done = [t for t in self.all_tasks if t.archived and t.status == Status.DONE]
        self.tasks: list[Task] = tasks
        # Última columna conocida de cada tarea: al cambiar de columna se le
        # quita la marca `planned`.
        self._status_seen = {t.id: t.status for t in tasks}
        self._build_lanes()

    def _build_lanes(self) -> None:
        last_done = wip_rules.last_done_by_objective(self.tasks + self.archived_done)
        self.lanes: list[Lane] = [
            Lane(
                objective=o,
                tasks=[t for t in self.tasks if t.objective == o.name],
                last_done=last_done.get(o.name),
            )
            for o in self.visible_objectives()
        ]

    def all_objectives(self) -> list[Objective]:
        return objectives.load_objectives(self.tasks_dir)

    def active_objectives(self) -> list[Objective]:
        return sorted(
            objectives.active_objectives(self.all_objectives()),
            key=lambda o: (o.priority, o.created_at),
        )

    def visible_objectives(self) -> list[Objective]:
        """Objetivos a mostrar como carril: activos primero, apagados al final."""
        return sorted(
            objectives.visible_objectives(self.all_objectives()),
            key=lambda o: (o.is_paused, o.priority, o.created_at),
        )

    def lane_for(self, objective_name: str) -> Lane | None:
        return next((l for l in self.lanes if l.name == objective_name), None)

    # ── orden de los paneles (la base del programa) ──────────────────────

    def sort_for_panels(self, tasks: list[Task]) -> list[Task]:
        """Orden común de Refinar, Próximo bache y Trabajar (PANEL_ORDER_HINT):

        1. Primero las que tienen fecha límite, luego el resto.
        2. Dentro de cada grupo, objetivo más podrido primero (por tramos del
           medidor) y, a igual podredumbre, objetivo más prioritario.
        3. Luego la fecha límite más cercana y la prioridad de la tarea."""
        rank = {
            lane.name: (-wip_rules.rot_level(lane.rot), lane.priority or 0)
            for lane in self.lanes
        }
        return sorted(
            tasks,
            key=lambda t: (
                0 if t.due_date else 1,
                rank.get(t.objective, (0, 99)),
                t.objective.lower(),
                t.due_date or date.max,
                t.priority,
                t.created_at,
            ),
        )

    def blocking_task(self, task: Task) -> Task | None:
        if not task.blocked_by:
            return None
        blocker = next((t for t in self.tasks if t.id == task.blocked_by), None)
        if blocker is None or blocker.status == Status.DONE:
            return None
        return blocker

    def panel_tasks(self, status: Status) -> list[Task]:
        """Tareas de una columna listas para Refinar / Próximo bache: sin
        bloquear, de objetivos encendidos y en el orden de los paneles."""
        active_names = {lane.name for lane in self.lanes if not lane.is_paused}
        return self.sort_for_panels(
            [
                t
                for t in self.tasks
                if t.status == status
                and t.objective in active_names
                and self.blocking_task(t) is None
            ]
        )

    def doing_tasks(self) -> list[Task]:
        """Panel Trabajar: todo lo En progreso de los carriles visibles."""
        visible = {lane.name for lane in self.lanes}
        return self.sort_for_panels(
            [t for t in self.tasks if t.status == Status.DOING and t.objective in visible]
        )

    @staticmethod
    def column_sort_key(task: Task):
        """Orden dentro de una columna en `akc ls`: fecha límite, prioridad, título."""
        return (task.due_date or date.max, task.priority, task.title.lower())

    # ── reglas ───────────────────────────────────────────────────────────

    def cannot_start_reason(self, task: Task) -> str | None:
        """Por qué `task` no puede pasar a doing ahora mismo (está bloqueada),
        o None si puede."""
        blocker = self.blocking_task(task)
        if blocker is not None:
            return f"blocked by {blocker.id} '{blocker.title}': finish that one first"
        return None

    # ── cambios ──────────────────────────────────────────────────────────

    def commit(self, task: Task) -> None:
        """Guarda una tarea con los efectos de cambiar de columna (como
        `_commit_task`): la marca de los paneles se quita al cambiar de
        columna o al llegar a En progreso/Hecho, y `refined_at` se pone al
        entrar en Refinadas y se borra al volver a Pendientes."""
        previous_status = self._status_seen.get(task.id)
        if previous_status != task.status:
            logger.info("task %s: %s → %s", task.id,
                        previous_status.value if previous_status else "new", task.status.value)
        if task.status in (Status.DOING, Status.DONE) or (
            previous_status is not None and previous_status != task.status
        ):
            task.planned = False
        self._status_seen[task.id] = task.status
        if task.status == Status.BACKLOG:
            task.refined_at = None
        elif task.status == Status.REFINED and task.refined_at is None:
            task.refined_at = date.today()
        storage.save_task(self.tasks_dir, task)
        self.tasks = [t for t in self.tasks if t.id != task.id]
        self.archived_done = [t for t in self.archived_done if t.id != task.id]
        self.all_tasks = [t for t in self.all_tasks if t.id != task.id] + [task]
        if not task.archived:
            self.tasks.append(task)
        elif task.status == Status.DONE:
            self.archived_done.append(task)
        self._build_lanes()

    @staticmethod
    def apply_status(task: Task, new_status: Status) -> None:
        """Cambia la columna con sus fechas (started_at / completed_at)."""
        task.status = new_status
        if task.status == Status.DOING and task.started_at is None:
            task.started_at = date.today()
        elif task.status not in (Status.DOING, Status.DONE):
            task.started_at = None
        if task.status == Status.DONE and task.completed_at is None:
            task.completed_at = date.today()
        elif task.status != Status.DONE:
            task.completed_at = None

    def move_to(self, task: Task, new_status: Status) -> str | None:
        if new_status == task.status:
            return None
        if new_status == Status.DOING:
            reason = self.cannot_start_reason(task)
            if reason:
                return reason
        self.apply_status(task, new_status)
        self.commit(task)
        return None

    def mark_done(self, task: Task) -> None:
        task.status = Status.DONE
        if task.completed_at is None:
            task.completed_at = date.today()
        self.commit(task)

    def set_status(self, tasks: list[Task], status: Status) -> list[Task]:
        """Pasa las tareas a `status` (p. ej. backlog → refine)."""
        for task in tasks:
            task.status = status
            self.commit(task)
        return tasks

    def start_tasks(self, tasks: list[Task]) -> tuple[list[Task], list[tuple[Task, str]]]:
        """Manda a doing las tareas dadas, en ese orden (el de los paneles).
        Las bloqueadas se quedan en refine, con el motivo."""
        started: list[Task] = []
        skipped: list[tuple[Task, str]] = []
        for task in tasks:
            reason = self.cannot_start_reason(task)
            if reason:
                skipped.append((task, reason))
                continue
            task.status = Status.DOING
            if task.started_at is None:
                task.started_at = date.today()
            self.commit(task)
            started.append(task)
        return started, skipped

    def archive(self, task: Task) -> None:
        task.archived = True
        self.commit(task)

    def unarchive(self, task: Task) -> None:
        task.archived = False
        self.commit(task)

    # ── búsqueda ─────────────────────────────────────────────────────────

    def find_task(self, ref: str, include_archived: bool = False) -> Task:
        """Busca por id exacto (a12, sin mayúsculas)."""
        ref = ref.strip().lower()
        pool = self.all_tasks if include_archived else self.tasks
        for t in pool:
            if t.id.lower() == ref:
                return t
        hint = "" if include_archived else " (if it's archived: akc unarchive <id>)"
        raise TaskNotFound(f"no task with id '{ref}'{hint}")

    def find_objective(self, ref: str, pool: list[Objective] | None = None) -> Objective:
        """Busca un objetivo por id (exacto) o por nombre (exacto o prefijo,
        sin mayúsculas)."""
        pool = [o for o in (pool or self.all_objectives()) if not o.is_deleted]
        ref_l = ref.strip().lower()
        for o in pool:
            if o.id == ref_l or o.name.lower() == ref_l:
                return o
        matches = [o for o in pool if ref_l and o.name.lower().startswith(ref_l)]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise TaskNotFound(f"no objective '{ref}'")
        raise AmbiguousTask(f"'{ref}' is ambiguous: " + ", ".join(o.name for o in matches))
