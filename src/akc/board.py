"""El tablero sin interfaz: carga, carriles por objetivo, orden de los paneles
y reglas (WIP, bloqueos, cambios de columna).

Es un port directo de la lógica de `KanbanApp` de la TUI (`_sort_for_panels`,
`_panel_tasks`, `_cannot_start_reason`, `_commit_task`, `start_planned_tasks`,
...). El orden de Refinar, Próximo bache y Trabajar es la base del programa:
no cambiar `sort_for_panels` sin cambiarlo también en la TUI.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from . import objectives, storage, wip_rules
from .models import ServiceClass, Status, Task
from .objectives import Objective
from .settings import BoardSettings, load_settings

STATUS_ORDER = [Status.BACKLOG, Status.REFINED, Status.DOING, Status.DONE]


def is_numeric_id(value: str) -> bool:
    return value.isdigit() and (value == "0" or not value.startswith("0"))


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
        objectives.ensure_default_objective(tasks_dir)
        self._migrate_task_objectives()
        self.renumbered = self._migrate_ids()
        self.reload()

    # ── carga ────────────────────────────────────────────────────────────

    def _migrate_ids(self) -> int:
        """Ids fáciles de teclear: toda tarea sin id numérico (las antiguas,
        o las que cree la TUI) recibe el siguiente número, por orden de
        creación, y se actualizan los `blocked_by` que la apuntaban. El
        archivo no se renombra. Devuelve cuántas se renumeraron."""
        tasks = sorted(storage.load_all_tasks(self.tasks_dir), key=lambda t: (t.created_at, t.id))
        seen: set[str] = set()
        pending: list[Task] = []
        for t in tasks:
            if is_numeric_id(t.id) and t.id not in seen:
                seen.add(t.id)
            else:
                pending.append(t)  # sin número, o número repetido
        if not pending:
            return 0
        next_id = max((int(i) for i in seen), default=0) + 1
        mapping: dict[str, str] = {}
        changed: dict[int, Task] = {}
        for t in pending:
            if not is_numeric_id(t.id):
                mapping[t.id] = str(next_id)
            t.id = str(next_id)
            next_id += 1
            changed[id(t)] = t
        for t in tasks:
            if t.blocked_by in mapping:
                t.blocked_by = mapping[t.blocked_by]
                changed[id(t)] = t
        for t in changed.values():
            storage.save_task(self.tasks_dir, t)
        return len(pending)

    def next_task_id(self) -> str:
        numbers = [int(t.id) for t in self.all_tasks if is_numeric_id(t.id)]
        return str(max(numbers, default=0) + 1)

    def _migrate_task_objectives(self) -> None:
        active = self.active_objectives()
        default_name = active[0].name if active else objectives.DEFAULT_OBJECTIVE_NAME
        storage.migrate_missing_objectives(
            self.tasks_dir, storage.load_all_tasks(self.tasks_dir), default_name
        )

    def reload(self) -> None:
        self.settings: BoardSettings = load_settings(self.tasks_dir)
        self.all_tasks = storage.load_all_tasks(self.tasks_dir)
        tasks = [t for t in self.all_tasks if not t.archived]
        # Tareas archivadas ya hechas: siguen contando para la podredumbre.
        self.archived_done = [t for t in self.all_tasks if t.archived and t.status == Status.DONE]
        s = self.settings
        storage.escalate_due_dates(
            self.tasks_dir,
            tasks,
            due_soon_days=s.due_soon_days,
            due_soon_cap=s.due_soon_priority_cap,
            due_urgent_days=s.due_urgent_days,
            due_urgent_cap=s.due_urgent_priority_cap,
        )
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
    def column_sort_key(task: Task, settings: BoardSettings):
        """Orden dentro de una columna del tablero (como `Column._sort_key`)."""
        fixed_date_urgent = task.service_class == ServiceClass.FIXED_DATE and (
            task.is_approaching(settings.approaching_days) or task.is_overdue
        )
        return (
            0 if fixed_date_urgent else 1,
            task.due_date or date.max,
            task.priority,
            task.title.lower(),
        )

    # ── reglas ───────────────────────────────────────────────────────────

    def cannot_start_reason(self, task: Task) -> str | None:
        """Por qué `task` no puede pasar a En progreso ahora mismo (bloqueo o
        límite de WIP), o None si puede."""
        settings = self.settings
        blocker = self.blocking_task(task)
        if blocker is not None:
            return f"Bloqueada por «{blocker.title}». Termina esa tarea primero."

        if task.service_class == ServiceClass.EXPEDITE:
            doing_count = sum(
                1
                for t in self.tasks
                if t.service_class == ServiceClass.EXPEDITE
                and t.status == Status.DOING
                and t.id != task.id
            )
            if doing_count >= settings.expedite_doing_limit:
                return (
                    f"Límite de WIP ({settings.expedite_doing_limit}) alcanzado "
                    "para tareas Expedito."
                )
        else:
            visible_names = [o.name for o in self.visible_objectives()]
            doing_count = wip_rules.global_doing_count(
                self.tasks, excluding_id=task.id, visible_names=visible_names
            )
            if doing_count >= settings.global_wip_limit:
                return (
                    f"Límite global de WIP ({settings.global_wip_limit}) alcanzado. "
                    "Termina la tarea en curso antes de empezar otra."
                )
        return None

    # ── cambios ──────────────────────────────────────────────────────────

    def commit(self, task: Task) -> None:
        """Guarda una tarea con los efectos de cambiar de columna (como
        `_commit_task`): la marca de los paneles se quita al cambiar de
        columna o al llegar a En progreso/Hecho, y `refined_at` se pone al
        entrar en Refinadas y se borra al volver a Pendientes."""
        previous_status = self._status_seen.get(task.id)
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

    def move(self, task: Task, delta: int) -> str | None:
        """`,` / `.` del tablero: una columna atrás / adelante. Devuelve el
        motivo si no se puede."""
        idx = STATUS_ORDER.index(task.status) + delta
        if not 0 <= idx < len(STATUS_ORDER):
            return "La tarea ya está en la primera/última columna."
        return self.move_to(task, STATUS_ORDER[idx])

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

    def refine_tasks(self, tasks: list[Task]) -> list[Task]:
        """«Pasar a refinadas»: Pendientes → Refinadas."""
        for task in tasks:
            task.status = Status.REFINED
            self.commit(task)
        return tasks

    def start_tasks(self, tasks: list[Task]) -> tuple[list[Task], list[tuple[Task, str]]]:
        """«Pasar a todo»: manda a En progreso las tareas dadas, en ese orden
        (el de los paneles), mientras el WIP lo permita. Las que no caben se
        quedan en Refinadas (y marcadas)."""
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
        """Busca por id (los antiguos no numéricos también por prefijo)."""
        ref = ref.strip().lower()
        pool = self.all_tasks if include_archived else self.tasks
        exact = [t for t in pool if t.id.lower() == ref]
        if exact:
            return exact[0]
        # Los ids numéricos solo valen exactos (que «4» nunca sea la 41).
        matches = [t for t in pool if t.id.lower().startswith(ref)] if ref and not ref.isdigit() else []
        if not matches:
            hint = "" if include_archived else " (si está archivada: akc unarchive ID)"
            raise TaskNotFound(f"No hay ninguna tarea con id «{ref}»{hint}.")
        if len(matches) > 1:
            ids = ", ".join(t.id for t in matches[:6])
            raise AmbiguousTask(f"«{ref}» es ambiguo: {ids}")
        return matches[0]

    def find_objective(self, ref: str, pool: list[Objective] | None = None) -> Objective:
        """Busca un objetivo por id, prefijo de id o nombre (sin mayúsculas)."""
        pool = [o for o in (pool or self.all_objectives()) if not o.is_deleted]
        ref_l = ref.strip().lower()
        for o in pool:
            if o.id == ref_l or o.name.lower() == ref_l:
                return o
        matches = [o for o in pool if o.id.startswith(ref_l) or o.name.lower().startswith(ref_l)]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise TaskNotFound(f"No hay ningún objetivo «{ref}».")
        raise AmbiguousTask(f"«{ref}» es ambiguo: " + ", ".join(o.name for o in matches))
