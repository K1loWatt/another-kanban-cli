"""akc: kanban por objetivos en la línea de órdenes. Texto plano, sin dependencias.

Las tareas se editan con vim (el propio archivo .md). Los listados de backlog,
refine y doing usan el orden de los paneles de la TUI (`Board.sort_for_panels`).
"""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import math
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

from . import __version__, cfd, config, objectives, recurring, wip_rules
from .board import STATUS_ORDER, AmbiguousTask, Board, TaskNotFound, is_numeric_id
from .models import ACCEPTANCE_CRITERIA_MARKER, ServiceClass, Status, Task
from .storage import DataError

ERROR_PREFIX = "# ERROR: "
STATUS_NAMES = {Status.BACKLOG: "backlog", Status.REFINED: "refined",
                Status.DOING: "doing", Status.DONE: "done"}
STATUSES = [STATUS_NAMES[s] for s in STATUS_ORDER]
TYPES = [c.value for c in ServiceClass]


log = logging.getLogger("akc")


class Error(Exception):
    pass


def red(text: str, stream=None) -> str:
    """Rojo solo si la salida (stderr por defecto) es una terminal y no hay NO_COLOR."""
    stream = stream or sys.stderr
    if stream.isatty() and not os.environ.get("NO_COLOR"):
        return f"\033[31m{text}\033[0m"
    return text


def warn(text: str) -> None:
    """Error o aviso para el usuario: en rojo por stderr, y al log."""
    log.warning(text)
    print(red(text), file=sys.stderr)


class Invalid(Exception):
    pass


# ── vim ──────────────────────────────────────────────────────────────────


def _open_editor(path: Path, line: int | None = None) -> bool:
    editor = shlex.split(config.get_editor())
    if Path(editor[0]).name in ("vim", "vi", "nvim"):
        # «silent edit» en vez de pasar el archivo: así vim no enseña el
        # mensaje «"/tmp/akc-.../x.md" 22L, 311B», que parece otro archivo.
        escaped = str(path).replace("\\", "\\\\").replace(" ", "\\ ")
        cmd = [*editor, "-c", f"silent edit {escaped}"] + (["-c", str(line)] if line else [])
    else:
        cmd = [*editor, str(path)]
    try:
        return subprocess.call(cmd) == 0
    except FileNotFoundError:
        raise Error(f"editor not found: {cmd[0]} (change it with AKC_EDITOR)")


def _with_error(text: str, message: str) -> str:
    lines = [l for l in text.splitlines() if not l.startswith(ERROR_PREFIX)]
    lines.insert(1 if lines and lines[0].strip() == "---" else 0, ERROR_PREFIX + message)
    return "\n".join(lines) + "\n"


def edit_text(text: str, validate, name: str, line: int | None = None):
    """Abre `text` en vim hasta que `validate` lo acepte; si no es válido se
    reabre con el error en la primera línea. Salir con `:cq` cancela.

    Se edita una copia (con el mismo nombre que la tarea) en una carpeta
    temporal: la tarea de verdad solo se escribe cuando la copia es válida,
    así nunca queda a medias ni con un error dentro."""
    with tempfile.TemporaryDirectory(prefix="akc-") as tmp:
        path = Path(tmp) / name
        path.write_text(text, encoding="utf-8")
        while True:
            if not _open_editor(path, line):
                return None
            edited = path.read_text(encoding="utf-8")
            clean = "\n".join(l for l in edited.splitlines() if not l.startswith(ERROR_PREFIX)) + "\n"
            try:
                return validate(clean)
            except Invalid as exc:
                warn(f"error: {exc}")
                path.write_text(_with_error(edited, str(exc)), encoding="utf-8")
                line = 2


def blocker_problem(board: Board, task: Task, ref: str) -> str | None:
    """Qué falla en «blocked_by: ref» (None si vale): tiene que ser otra
    tarea, sin archivar, del mismo objetivo."""
    if not ref:
        return None
    blocker = next((t for t in board.tasks if t.id == ref.lower()), None)
    if blocker is None:
        return f"blocked_by: no task with id '{ref}'"
    if blocker.id == task.id:
        return "blocked_by: a task can't block itself"
    if blocker.objective != task.objective:
        return (f"blocked_by: {blocker.id} belongs to {blocker.objective}; it must be a task "
                f"of {task.objective}")
    return None


def validate_task(board: Board, text: str, original: Task | None) -> Task:
    try:
        task = Task.from_markdown(text)
    except Exception as exc:
        raise Invalid(f"can't read the header: {exc}")
    task.title = task.title.strip()
    if not task.title or task.title == "Untitled":
        raise Invalid("the title is required")
    if not task.acceptance_criteria:
        raise Invalid(f"the acceptance criteria are required (below '{ACCEPTANCE_CRITERIA_MARKER}')")
    if task.service_class == ServiceClass.FIXED_DATE and not task.due_date:
        raise Invalid("a fixed_date task needs a due_date (YYYY-MM-DD)")
    if original is None or task.objective != original.objective:
        names = {o.name.lower(): o.name for o in board.visible_objectives()}
        if task.objective.lower() not in names:
            raise Invalid(f"unknown objective '{task.objective}' (there are: {', '.join(names.values())})")
        task.objective = names[task.objective.lower()]
    if original is not None:
        task.id, task.created_at, task.path = original.id, original.created_at, original.path
    task.blocked_by = task.blocked_by.strip().lower()
    problem = blocker_problem(board, task, task.blocked_by)
    if problem:
        raise Invalid(problem)
    new_status = task.status
    if new_status == Status.DOING and (original is None or original.status != Status.DOING):
        reason = board.cannot_start_reason(task)
        if reason:
            raise Invalid(reason)
    if original is not None:
        task.started_at, task.completed_at = original.started_at, original.completed_at
    task.updated_at = datetime.now()
    Board.apply_status(task, new_status)
    return task


# ── preguntas al crear ───────────────────────────────────────────────────


def shortcut_letters(options: list[str]) -> dict[str, int | None]:
    """Una letra distinta para cada opción, como los atajos de un menú: la
    inicial si está libre y, si otra opción ya la tiene, la siguiente letra
    libre de su nombre (Salud → s, Sistema → i; doing → d, done → o).
    Devuelve la posición de esa letra en el nombre (None si no queda ninguna)."""
    used: set[str] = set()
    out: dict[str, int | None] = {}
    for o in options:
        out[o] = None
        for i, ch in enumerate(o):
            if ch.isalnum() and ch.lower() not in used:
                used.add(ch.lower())
                out[o] = i
                break
    return out


def match_option(raw: str, options: list[str]) -> str:
    """El valor exacto, su letra de atajo («f» → fixed_date, «i» → Sistema si
    Salud ya tiene la s) o el principio de una sola opción. Si no hay o hay
    varias, ValueError."""
    low = raw.strip().lower()
    exact = [o for o in options if o.lower() == low]
    if exact:
        return exact[0]
    if len(low) == 1:
        for o, i in shortcut_letters(options).items():
            if i is not None and o[i].lower() == low:
                return o
    found = [o for o in options if low and o.lower().startswith(low)]
    if len(found) == 1:
        return found[0]
    if found:
        raise ValueError(f"'{raw}' could be {', '.join(found)}: type more letters")
    raise ValueError(f"choose one of: {', '.join(options)}")


def option_hint(options: list[str]) -> str:
    """Las opciones con su letra de atajo entre paréntesis:
    (s)tandard, (f)ixed_date; (S)alud, S(i)stema; (d)oing, d(o)ne."""
    out = []
    for o, i in shortcut_letters(options).items():
        out.append(o if i is None else f"{o[:i]}({o[i]}){o[i + 1:]}")
    return ", ".join(out)


def ask(label: str, *, options: list[str] | None = None, default: str = "",
        required: bool = False, convert=None):
    """Pregunta por la terminal. Enter acepta el valor entre corchetes. Con
    `options` basta con la letra entre paréntesis (o el principio del nombre)."""
    hint = f" {option_hint(options)}" if options else ""
    shown = f" [{default}]" if default else ""
    while True:
        try:
            raw = input(f"{label}{hint}{shown}: ").strip() or default
        except EOFError:
            raise Error("cancelled")
        if "\ufffd" in raw:
            print(red("  invalid character, type it again", sys.stdout))
            continue
        if not raw:
            if required:
                print(red("  required", sys.stdout))
                continue
            return None
        if options:
            try:
                raw = match_option(raw, options)
            except ValueError as exc:
                print(red(f"  {exc}", sys.stdout))
                continue
        if convert:
            try:
                return convert(raw)
            except ValueError as exc:
                print(red(f"  {exc}", sys.stdout))
                continue
        return raw


def parse_date(text: str) -> date:
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text.strip(), fmt).date()
        except ValueError:
            pass
    raise ValueError("use dd/mm/yyyy, e.g. 24/12/2026")


def positive_int(text: str) -> int:
    if text.isdigit() and int(text) >= 1:
        return int(text)
    raise argparse.ArgumentTypeError(f"invalid number '{text}': use 1 or more")


def parse_optional_date(text: str) -> date | str:
    """Para --due: una fecha, o "" para quitarla."""
    if not text.strip():
        return ""
    try:
        return parse_date(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid date '{text}': use dd/mm/yyyy, e.g. 24/12/2026")


def parse_priority(text: str) -> int:
    if text.isdigit() and 0 <= int(text) <= 5:
        return int(text)
    raise ValueError("a number from 0 to 5")


def priority_arg(text: str) -> int:
    """parse_priority para argparse (mensaje de error claro)."""
    try:
        return parse_priority(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid priority '{text}': use a number from 0 to 5")


# ── utilidades ───────────────────────────────────────────────────────────


def pick(board: Board, listing: list[Task], refs: list[str], source: str) -> list[Task]:
    """Ids → tareas de `listing` (la columna anterior), en el orden del listado.
    Si alguna no está, no se mueve ninguna."""
    chosen = [board.find_task(r) for r in refs]
    ids = {t.id for t in chosen}
    missing = [t for t in chosen if t.id not in {x.id for x in listing}]
    if missing:
        t = missing[0]
        raise Error(f"task {t.id} ({STATUS_NAMES[t.status]}) is not in '{source}'")
    return [t for t in listing if t.id in ids]


PER_PAGE = 20


def rot_text(board: Board, objective: str) -> str:
    """Qué tan podrido está el objetivo: % del plazo sin terminar nada
    (100% = podrido) y la palabra del medidor de la TUI."""
    lane = board.lane_for(objective)
    if lane is None:
        return "-"
    if lane.is_paused:
        return "paused"
    return f"{round(lane.rot * 100)}% {wip_rules.rot_label(lane.rot)}"


def print_table(headers: list[str], rows: list[list[str]], page: int = 1,
                per_page: int = PER_PAGE, flex: int = 1, what: str = "tasks") -> None:
    """Tabla de columnas fijas con cabecera. Los anchos salen de todas las filas
    (no solo de la página), así no se mueven al cambiar de página. La columna
    `flex` (el título) se recorta para caber en la terminal."""
    if not rows:
        print(f"(no {what})")
        return
    pages = max(1, math.ceil(len(rows) / per_page))
    if not 1 <= page <= pages:
        raise Error(f"page {page} doesn't exist (there are {pages})")
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(headers)]
    room = shutil.get_terminal_size((100, 24)).columns - sum(widths) + widths[flex] - 2 * (len(widths) - 1)
    widths[flex] = max(len(headers[flex]), min(widths[flex], room))

    def line(cells: list[str]) -> str:
        out = []
        for i, cell in enumerate(cells):
            if len(cell) > widths[i]:
                cell = cell[: widths[i] - 1] + "…"
            out.append(cell.ljust(widths[i]))
        return "  ".join(out).rstrip()

    print(line(headers))
    for row in rows[(page - 1) * per_page : page * per_page]:
        print(line(row))
    print(page_footer(page, pages, len(rows), what))


def page_footer(page: int, pages: int, total: int, what: str) -> str:
    """Siempre al pie de un listado: en qué página estás, cuántas hay y si
    quedan más (y cómo verlas)."""
    text = f"page {page}/{pages} · {total} {what}"
    left = pages - page
    if left:
        text += f" · {left} more page{'s' if left > 1 else ''}, next: --page {page + 1}"
    elif pages > 1:
        text += " · last page"
    return text


def print_tasks(board: Board, tasks: list[Task], a, with_status: bool = False) -> None:
    headers = ["ID", "TASK"] + (["STATUS"] if with_status else []) + ["OBJECTIVE", "ROT"]
    rows = [
        [t.id, t.title] + ([STATUS_NAMES[t.status]] if with_status else [])
        + [t.objective, rot_text(board, t.objective)]
        for t in tasks
    ]
    print_table(headers, rows, a.page, a.per_page)


def only_objective(board: Board, tasks: list[Task], a) -> list[Task]:
    if not getattr(a, "objective", None):
        return tasks
    name = board.find_objective(a.objective).name
    return [t for t in tasks if t.objective == name]


def parse_status(value: str) -> Status:
    """backlog, refined, doing, done, su letra (b, r, d, o) o su principio."""
    try:
        name = match_option(value, STATUSES)
    except ValueError as exc:
        raise Error(f"invalid status: {exc}")
    return next(s for s, n in STATUS_NAMES.items() if n == name)


def status_arg(text: str) -> str:
    try:
        return STATUS_NAMES[parse_status(text)]
    except Error as exc:
        raise argparse.ArgumentTypeError(str(exc))


def type_arg(text: str) -> str:
    try:
        return match_option(text, TYPES)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid type: {exc}")


# ── tareas ───────────────────────────────────────────────────────────────


def cmd_ls(board: Board, a) -> None:
    lanes = board.lanes
    if a.objective:
        obj = board.find_objective(a.objective)
        lanes = [l for l in lanes if l.objective.id == obj.id]
    statuses = [parse_status(a.status)] if a.status else [s for s in STATUS_ORDER if a.all or s != Status.DONE]
    tasks = [
        t
        for lane in lanes
        for status in statuses
        for t in sorted((t for t in lane.tasks if t.status == status),
                        key=Board.column_sort_key)
    ]
    print_tasks(board, tasks, a, with_status=True)


# Cada orden lleva el nombre de la columna: sin ids lista esa columna; con
# ids mete en ella tareas de la columna anterior
# (backlog → refine → doing → done).


def cmd_backlog(board: Board, a) -> None:
    print_tasks(board, only_objective(board, board.panel_tasks(Status.BACKLOG), a), a)


def cmd_refined(board: Board, a) -> None:
    print_tasks(board, only_objective(board, board.panel_tasks(Status.REFINED), a), a)


def cmd_doing(board: Board, a) -> None:
    print_tasks(board, only_objective(board, board.doing_tasks(), a), a)


def done_tasks(board: Board) -> list[Task]:
    """Hechas (sin archivar) de los objetivos del tablero, la más reciente primero."""
    visible = {o.name for o in board.visible_objectives()}
    done = [t for t in board.tasks if t.status == Status.DONE and t.objective in visible]
    return sorted(done, key=lambda t: t.completed_at or date.min, reverse=True)


def cmd_done(board: Board, a) -> None:
    print_tasks(board, only_objective(board, done_tasks(board), a), a)


def cmd_move(board: Board, a) -> None:
    """akc <id>... <estado>: mueve tareas de la columna anterior a <estado>
    (backlog → refined → doing → done; refined → backlog para devolverlas)."""
    target = parse_status(a.status)
    if target == Status.REFINED:
        for t in board.set_status(pick(board, board.panel_tasks(Status.BACKLOG), a.ids,
                                       "akc backlog"), Status.REFINED):
            print(f"{t.id}  refined  {t.title}")
    elif target == Status.DOING:
        started, skipped = board.start_tasks(
            pick(board, board.panel_tasks(Status.REFINED), a.ids, "akc refined"))
        for t in started:
            print(f"{t.id}  doing  {t.title}")
        for t, reason in skipped:
            warn(f"{t.id}  can't start: {reason}")
    elif target == Status.DONE:
        for t in pick(board, board.doing_tasks(), a.ids, "akc doing"):
            board.mark_done(t)
            print(f"{t.id}  done  {t.title}")
    else:
        for t in board.set_status(pick(board, board.panel_tasks(Status.REFINED), a.ids,
                                       "akc refined"), Status.BACKLOG):
            print(f"{t.id}  backlog  {t.title}")


FIELD_NAMES = ("title", "objective", "type", "priority", "due", "labels", "status",
               "blocked_by", "description", "criteria")


def given(a, field: str) -> bool:
    return getattr(a, field, None) is not None


def apply_flags(board: Board, task: Task, a) -> None:
    """Copia en `task` los campos indicados con flags (sin validar reglas)."""
    if given(a, "title"):
        task.title = a.title.strip()
    if given(a, "objective"):
        task.objective = board.find_objective(a.objective, board.visible_objectives()).name
    if given(a, "type"):
        task.service_class = ServiceClass(a.type)
    if given(a, "priority"):
        task.priority = a.priority
    if given(a, "due"):
        task.due_date = a.due or None
    if given(a, "labels"):
        task.labels = [l.strip() for l in a.labels.split(",") if l.strip()]
    if given(a, "status"):
        task.status = parse_status(a.status)
    if given(a, "blocked_by"):
        task.blocked_by = a.blocked_by.strip().lower()
    if given(a, "description"):
        task.description = a.description.strip()
    if given(a, "criteria"):
        task.acceptance_criteria = a.criteria.strip()


def check(board: Board, task: Task, original: Task | None) -> Task:
    """Mismas reglas que al guardar en vim."""
    try:
        return validate_task(board, task.to_markdown(), original)
    except Invalid as exc:
        raise Error(str(exc))


def cmd_new(board: Board, a) -> None:
    names = [o.name for o in board.visible_objectives()]
    if not names:
        raise Error("there are no objectives: create one with 'akc objective add'")
    active = board.active_objectives()
    task = Task(id=board.next_task_id(), title="")
    apply_flags(board, task, a)
    # Se pregunta solo lo que no se haya dado con flags (con -y, nada).
    asking = not a.yes
    if not given(a, "title"):
        task.title = ask("Title", required=True) if asking else ""
        if not task.title:
            raise Error("missing title (--title)")
    if not given(a, "objective"):
        default = active[0].name if active else names[0]
        task.objective = ask("Objective", options=names, default=default) if asking else default
    if not given(a, "type") and asking:
        task.service_class = ServiceClass(ask("Type", options=TYPES, default="standard"))
    if not given(a, "priority") and asking:
        task.priority = ask("Priority (0 = highest … 5 = lowest)", default="3", convert=parse_priority)
    if not given(a, "due") and asking:
        fixed = task.service_class == ServiceClass.FIXED_DATE
        label = "Due date (dd/mm/yyyy" + (", required)" if fixed else ", empty = none)")
        task.due_date = ask(label, required=fixed, convert=parse_date)
    if not given(a, "labels") and asking:
        labels = ask("Labels (comma separated, empty = none)") or ""
        task.labels = [l.strip() for l in labels.split(",") if l.strip()]
    if not given(a, "blocked_by") and asking:
        def blocker(ref: str) -> str:
            problem = blocker_problem(board, task, ref)
            if problem:
                raise ValueError(problem)
            return ref.lower()
        task.blocked_by = ask(f"Blocked by (id of a task in {task.objective}, empty = none)",
                              convert=blocker) or ""
    if not given(a, "status") and asking:
        task.status = parse_status(ask("Status", options=STATUSES, default="backlog"))
    Board.apply_status(task, task.status)

    if given(a, "criteria"):
        saved = check(board, task, None)  # todo dado por flags: sin vim
    else:
        # vim: descripción, criterio de aceptación y el resto
        head = task.to_markdown().split("\n---\n", 1)[0] + "\n---\n"
        text = f"{head}\n{task.description}\n\n{ACCEPTANCE_CRITERIA_MARKER}\n\n\n"
        print("Opening vim: write the description and the acceptance criteria (:wq saves, :cq cancels)")
        saved = edit_text(text, lambda t: validate_task(board, t, None), task.filename(),
                          line=head.count("\n") + 2)
        if saved is None:
            print("cancelled: nothing created")
            return
    board.commit(saved)
    print(f"{saved.id}  created  {saved.title}")


def cmd_edit(board: Board, a) -> None:
    original = board.find_task(a.id)
    if any(given(a, f) for f in FIELD_NAMES):
        # Con flags: se cambian esos campos directamente, sin vim.
        task = Task.from_markdown(original.to_markdown())
        apply_flags(board, task, a)
        task = check(board, task, original)
    else:
        task = edit_text(original.path.read_text(encoding="utf-8"),
                         lambda t: validate_task(board, t, original), original.path.name)
        if task is None:
            print("cancelled: no changes")
            return
    board.commit(task)
    print(f"{task.id}  saved  {task.title}")


def cmd_show(board: Board, a) -> None:
    print(board.find_task(a.id, include_archived=True).path.read_text(encoding="utf-8"), end="")


def cmd_mv(board: Board, a) -> None:
    task = board.find_task(a.id)
    reason = board.move_to(task, parse_status(a.status))
    if reason:
        raise Error(reason)
    print(f"{task.id}  {STATUS_NAMES[task.status]}  {task.title}")


def cmd_archive(board: Board, a) -> None:
    for ref in a.ids:
        task = board.find_task(ref)
        board.archive(task)
        print(f"{task.id}  archived  {task.title}")


def cmd_unarchive(board: Board, a) -> None:
    for ref in a.ids:
        task = board.find_task(ref, include_archived=True)
        board.unarchive(task)
        print(f"{task.id}  unarchived  {task.title}")


def cmd_metrics(board: Board, a) -> None:
    names = {l.name for l in board.lanes if not l.is_paused}
    if a.objective:
        names = {board.find_objective(a.objective).name}
    tasks = [t for t in board.tasks + board.archived_done if t.objective in names]
    start = cfd.first_day(tasks)
    if start is None:
        print("(no tasks)")
        return
    today = date.today()
    max_days = max(1, a.width - cfd.Y_AXIS_WIDTH)
    start = today - timedelta(days=a.days - 1) if a.days else min(start, today - timedelta(days=13))
    start = max(start, today - timedelta(days=max_days - 1))
    series = cfd.cumulative_flow(tasks, start, today)
    print("\n".join(cfd.render_cfd(series, a.width, a.height)))
    print(cfd.legend(series[-1]))


# ── objetivos ────────────────────────────────────────────────────────────


def cmd_objective_ls(board: Board, a) -> None:
    shown = board.visible_objectives()
    if a.all:
        shown += [o for o in board.all_objectives() if o.is_closed]
    states = {"active": "active", "paused": "paused", "closed": "closed"}
    rows = [[o.id, o.name, f"P{o.priority}", states.get(o.status, o.status),
             rot_text(board, o.name) if o.is_active else "-"] for o in shown]
    print_table(["ID", "OBJECTIVE", "PRIORITY", "STATE", "ROT"], rows, a.page, a.per_page,
                flex=1, what="objectives")


def cmd_objective_tasks(board: Board, a) -> None:
    """Las tareas de un objetivo, por estado, con paginación (como akc ls -o)."""
    a.objective = a.ref
    cmd_ls(board, a)


def cmd_objective_add(board: Board, a) -> None:
    if any(o.name.lower() == a.name.lower() for o in board.all_objectives() if not o.is_deleted):
        raise Error(f"objective {a.name} already exists")
    o = objectives.add_objective(board.tasks_dir, a.name, a.description, a.reason or "", a.priority)
    print(f"{o.id}  {o.name}  created")


def cmd_objective_state(board: Board, a) -> None:
    o = board.find_objective(a.name)
    actions = {
        "pause": objectives.pause_objective,
        "resume": objectives.unpause_objective,
        "close": objectives.close_objective,
        "reopen": objectives.reopen_objective,
        "delete": objectives.delete_objective,
    }
    actions[a.action](board.tasks_dir, o.id)
    print(f"{o.name}  {a.action}")


def cmd_objective_priority(board: Board, a) -> None:
    o = board.find_objective(a.name)
    objectives.set_priority(board.tasks_dir, o.id, a.priority)
    print(f"{o.name}  P{a.priority}")


# ── repetitivas ──────────────────────────────────────────────────────────


def load_repetitive(board: Board) -> list[recurring.RecurringTask]:
    """Carga las repetitivas dando id numérico a las que no lo tengan."""
    items = recurring.load_recurring_tasks(board.tasks_dir)
    used = {r.id for r in items if is_numeric_id(r.id)}
    pending = [r for r in sorted(items, key=lambda r: r.created_at) if not is_numeric_id(r.id)]
    if pending:
        next_id = max((int(i) for i in used), default=0) + 1
        for r in pending:
            r.id, next_id = str(next_id), next_id + 1
        recurring.save_recurring_tasks(board.tasks_dir, items)
    return items


def due_of(r: recurring.RecurringTask) -> date:
    return (r.last_done or r.created_at) + timedelta(days=r.interval_days)


def find_repetitive(board: Board, ref: str) -> recurring.RecurringTask:
    item = next((r for r in load_repetitive(board) if r.id == ref), None)
    if item is None:
        raise Error(f"no repetitive task with id {ref} (see them with 'akc repetitive')")
    return item


def cmd_repetitive_ls(board: Board, a) -> None:
    rows = [[r.id, r.name, due_of(r).strftime("%d/%m/%Y"), f"{r.interval_days} days"]
            for r in sorted(load_repetitive(board), key=due_of)]
    print_table(["ID", "NAME", "DUE", "EVERY"], rows, a.page, a.per_page, what="repetitive tasks")


def cmd_repetitive_add(board: Board, a) -> None:
    items = load_repetitive(board)
    item = recurring.RecurringTask(
        name=a.name, interval_days=a.days,
        id=str(max((int(r.id) for r in items if is_numeric_id(r.id)), default=0) + 1),
    )
    recurring.save_recurring_tasks(board.tasks_dir, items + [item])
    print(f"{item.id}  {item.name}  every {item.interval_days} days")


def cmd_repetitive_done(board: Board, a) -> None:
    when = parse_date(a.date) if a.date else date.today()
    for ref in a.ids:
        item = find_repetitive(board, ref)
        recurring.mark_done(board.tasks_dir, item.id, when)
        print(f"{item.id}  done on {when.strftime('%d/%m/%Y')}  {item.name}")


def cmd_repetitive_rm(board: Board, a) -> None:
    for ref in a.ids:
        item = find_repetitive(board, ref)
        recurring.remove_recurring_task(board.tasks_dir, item.id)
        print(f"{item.id}  removed  {item.name}")


# ── ajustes ──────────────────────────────────────────────────────────────


def cmd_settings_ls(board: Board, a) -> None:
    print(f"tasks_dir={board.tasks_dir}")
    print(f"log={config.LOG_PATH}")


def cmd_settings_set(board: Board, a) -> None:
    if a.key != "tasks_dir":
        raise Error(f"unknown setting: {a.key} (the only one is tasks_dir)")
    config.save_tasks_dir(Path(a.value).expanduser())
    print(f"tasks_dir={Path(a.value).expanduser()}")


# ── help and parser (help text in English) ──────────────────────────────

MOVE_HELP = """\
Move tasks to the next column. Usually written without "move":
akc <id>... <status>.

  refined   from the backlog list (akc backlog)
  doing     from the refined list (akc refined); blocked ones stay
  done      from the doing list (akc doing)
  backlog   from the refined list, to send them back

The tasks are processed in the order of their list. If one of them isn't in
that list, none is moved. To move a task anywhere: akc mv <id> <status>.
"""

ID_HELP = "task id: the letter and number on the left of every listing (e.g. a12)"
OBJ_HELP = "objective id (first column of akc objective) or name"
FMT = argparse.RawDescriptionHelpFormatter

MAIN_USAGE = "akc [--tasks-dir <dir>] <command> [<args>]"

MAIN_HELP = """\
Objective-based kanban. Every task is a markdown file; tasks are created and
edited with vim.

Workflow:
  backlog --akc <id> refined--> refined --akc <id> doing--> doing
          --akc <id> done--> done

Tasks are referred to by <id>: a letter and up to 3 digits (a1, a12, b7...),
shown on the left of every listing. To move tasks: akc <id>... <status>
(several ids at once; its letter is enough: b, r, d = doing, o = done).
backlog, refined and doing list tasks in the board's priority order:
first the ones with a due date; then the most neglected ("rotten") objective
and, on a tie, the highest-priority objective; then the nearest due date; then
the task's own priority.

Workflow commands:
  backlog                     list backlog tasks, in order
  refined                     list refined tasks (ready to do), in order;
                              alias: refine
  doing                       list doing tasks, in order
  done                        list done tasks, newest first
  <id>... refined             move tasks from the backlog list to refined
  <id>... doing               start tasks from the refined list (blocked ones
                              stay in refined)
  <id>... done                finish tasks from the doing list
  <id>... backlog             send refined tasks back to the backlog

  Listings show ID  TASK  OBJECTIVE  ROT (how rotten the objective is:
  100% = a full deadline without finishing anything), 20 per page. Every
  listing ends with "page X/Y" and how many pages are left. Options:
  -o <objective> (only that objective), --page <n>, --per-page <n>.

Task commands:
  ls [-o <objective>] [-s <status>] [-a] [--page <n>]
                              list tasks, grouped by objective
  new [<field flags>] [-y]    create a task (asks for the fields, then opens vim);
                              alias: add
  edit <id> [<field flags>]   edit a task in vim, or change fields with flags
  show <id>                   print the task's file
  mv <id> <status>            change a task's status (any column to any other)
  archive <id>...             archive tasks (the file is never deleted)
  unarchive <id>...           restore archived tasks
  metrics [-d <days>] [-W <width>] [-H <height>] [-o <objective>]
                              cumulative flow diagram

Other commands:
  objective [<subcommand>]    manage objectives        (akc objective -h);
                              alias: obj. Objectives have numeric ids too;
                              <objective> is that id or the name.
                              obj tasks <objective> lists its tasks
  repetitive [<subcommand>]   manage repetitive tasks  (akc repetitive -h)
  settings [set <key> <value>]
                              show or change settings  (akc settings -h)
  help [<command>]            show this help, or a command's help

options:
  -h, --help                  show this help
  -V, --version               show the version
  --tasks-dir <dir>           tasks folder to use (default: $AKC_TASKS_DIR,
                              else tasks_dir in ~/.akc/config.json, else
                              ~/.akc/tasks)
"""

MAIN_EXAMPLES = """\
examples:
  akc backlog                 show the backlog, in order
  akc a12 a15 refined         move tasks a12 and a15 (from backlog) to refined
  akc refined                 show refined tasks, in order
  akc a15 doing               start task a15 (from refined)
  akc doing                   show what's in progress
  akc a15 a16 done            finish tasks a15 and a16 (from doing)
  akc done                    show finished tasks
  akc new                     create a task
  akc edit a12 -p 1           set task a12's priority to 1

Run "akc <command> -h" (or "akc help <command>") for details on a command.
"""

OBJECTIVE_HELP = """\
Objectives group tasks: every task belongs to exactly one objective (a lane of
the board). Every objective has a number, its <id> (first column of
"akc objective"); wherever <objective> is asked you can give that id or the
name (case-insensitive, a unique prefix is enough).
"akc obj" is a short alias of "akc objective".

Subcommands:
  (none), ls [-a]             list objectives: id  name  priority  state  rot
                              (-a also shows closed ones)
  tasks <objective> [-s <status>] [-a] [--page <n>] [--per-page <n>]
                              list that objective's tasks (done ones only with
                              -a), 20 per page; same as akc ls -o <objective>
  add <name> <description> [-p <0-5>] [-r <reason>]
                              create an objective; <description> is required,
                              -p sets its priority (0 = highest, default 3),
                              -r its motivation ("why")
  pause <objective>           switch off: stops counting as active and stops
                              rotting; its tasks stay and can still be edited
  resume <objective>          switch a paused objective back on
  close <objective>           close: hidden together with its tasks (nothing
                              is deleted)
  reopen <objective>          reopen a closed objective
  delete <objective>          hide everywhere (nothing is deleted from disk)
  priority <objective> <0-5>  change its priority (0 = highest, 5 = lowest)
"""

OBJECTIVE_EXAMPLES = """\
examples:
  akc objective
  akc objective add Web "Rebuild the website" -p 1 -r "more clients"
  akc objective tasks 2
  akc objective tasks Web -s backlog --page 2
  akc objective pause 2
  akc objective priority Web 0
  akc objective close Web
"""

REPETITIVE_HELP = """\
Repetitive tasks are chores that come back every N days (e.g. cleaning the
bathroom). They live outside the board, in recurring.json. They are referred to
by <id>: the number on the left of the listing.

Subcommands:
  (none), ls                  list them, most urgent first:
                              id  next due date  interval  name
  add <name> <days>           add one that must be done every <days> days
                              (quote <name> if it has spaces)
  done <id>... [--date <dd/mm/yyyy>]
                              mark as done today (or on --date)
  rm <id>...                  remove them
"""

REPETITIVE_EXAMPLES = """\
examples:
  akc repetitive
  akc repetitive add "Clean bathroom" 14
  akc repetitive done 3
  akc repetitive done 3 4 --date 01/12/2026
  akc repetitive rm 3
"""

SETTINGS_KEYS = """\
Keys:
  tasks_dir                   tasks folder (saved in ~/.akc/config.json)
"""


def build_parser() -> argparse.ArgumentParser:
    p = Parser(prog="akc", usage=MAIN_USAGE, description=MAIN_HELP,
                                epilog=MAIN_EXAMPLES, formatter_class=FMT, add_help=False)
    p.add_argument("-h", "--help", action="help", help=argparse.SUPPRESS)
    p.add_argument("-V", "--version", action="version", version=__version__, help=argparse.SUPPRESS)
    p.add_argument("--tasks-dir", metavar="<dir>", help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="cmd", metavar="<command>", help=argparse.SUPPRESS, prog="akc")

    def add(parent, name, func, description, epilog="", usage=None, aliases=()):
        s = parent.add_parser(name, description=description, epilog=epilog,
                              formatter_class=FMT, usage=usage, aliases=list(aliases))
        s.set_defaults(func=func)
        return s

    def ids(s, required: bool, help_text: str = ID_HELP):
        s.add_argument("ids", nargs="+" if required else "*", metavar="<id>", help=help_text)

    def listing_flags(s, objective: bool = True):
        if objective:
            s.add_argument("-o", "--objective", metavar="<objective>",
                           help="only list this objective's tasks")
        s.add_argument("--page", type=positive_int, default=1, metavar="<n>",
                       help=f"page to show ({PER_PAGE} rows per page by default)")
        s.add_argument("--per-page", type=positive_int, default=PER_PAGE, metavar="<n>",
                       help=f"rows per page (default {PER_PAGE})")

    # workflow: una orden por columna para listar; akc <id>... <estado> para mover
    s = add(sub, "backlog", cmd_backlog,
            "List backlog tasks (not blocked, from active objectives), in priority\n"
            "order. Move them on with: akc <id>... refined",
            "examples:\n  akc backlog\n  akc backlog -o Web\n  akc backlog --page 2")
    listing_flags(s)
    s = add(sub, "refined", cmd_refined,
            "List refined tasks (ready to do), in priority order.\n"
            "Move them on with: akc <id>... doing. Alias: akc refine.",
            "examples:\n  akc refined\n  akc refine -o Web", aliases=["refine"])
    listing_flags(s)
    s = add(sub, "doing", cmd_doing,
            "List doing tasks, in priority order. Finish them with: akc <id>... done",
            "examples:\n  akc doing\n  akc doing -o Web")
    listing_flags(s)
    s = add(sub, "done", cmd_done,
            "List done tasks, newest first (archived ones aren't shown).",
            "examples:\n  akc done\n  akc done --page 2")
    listing_flags(s)
    s = add(sub, "move", cmd_move, MOVE_HELP,
            "examples:\n  akc a12 refined\n  akc a12 a15 doing\n  akc a15 done\n"
            "  akc a12 r          (the letter is enough: b, r, d = doing, o = done)",
            usage="akc <id>... <status>")
    s.add_argument("ids", nargs="+", metavar="<id>", help=ID_HELP + "; several allowed")
    s.add_argument("status", metavar="<status>", help=option_hint(STATUSES))

    # tasks
    s = add(sub, "ls", cmd_ls,
            "List the tasks of every objective (done ones only with -a), grouped by\n"
            "objective. Columns: ID  TASK  STATUS  OBJECTIVE  ROT.",
            "examples:\n  akc ls\n  akc ls -o Web\n  akc ls -s doing\n  akc ls -a --page 2")
    s.add_argument("-o", "--objective", metavar="<objective>", help="only this objective's tasks (id or name)")
    s.add_argument("-s", "--status", metavar="<status>", help=f"only this status: {', '.join(STATUSES)}")
    s.add_argument("-a", "--all", action="store_true", help="include done tasks")
    listing_flags(s, objective=False)

    def field_flags(s, editing: bool) -> None:
        g = s.add_argument_group("field flags" + (" (only the ones you pass change)" if editing else ""))
        g.add_argument("--title", metavar="<text>", help="title")
        g.add_argument("-o", "--objective", metavar="<objective>", help="objective id or name")
        g.add_argument("--type", type=type_arg, metavar="<type>",
                       help="type: " + option_hint(TYPES) + " (the letter is enough)")
        g.add_argument("-p", "--priority", type=priority_arg, metavar="<0-5>",
                       help="priority: 0 = highest … 5 = lowest")
        g.add_argument("--due", type=parse_optional_date, metavar="<dd/mm/yyyy>",
                       help='due date ("" removes it)')
        g.add_argument("--labels", metavar="<a,b>", help='comma-separated labels ("" removes them)')
        g.add_argument("-s", "--status", type=status_arg, metavar="<status>",
                       help="status: " + option_hint(STATUSES))
        g.add_argument("--blocked-by", metavar="<id>",
                       help='id of the task (same objective) blocking it ("" removes it)')
        g.add_argument("-d", "--description", metavar="<text>", help="description")
        g.add_argument("-c", "--criteria", metavar="<text>", help="acceptance criteria")

    s = add(sub, "new", cmd_new, aliases=["add"], description=
            "Create a task. Asks for title, objective, type, priority, due date, labels,\n"
            "blocked by (id of a task of the same objective) and status (Enter accepts\n"
            "the value in brackets; for options the letter in parentheses is enough),\n"
            "then opens vim to write the description and the acceptance criteria\n"
            "(required). :wq saves, :cq cancels.\n\n"
            "Fields passed as flags are not asked. With -y nothing is asked (missing\n"
            "fields take their default). With -c/--criteria vim is not opened.\n\n"
            "Types: standard; fixed_date (needs a due date); expedite (urgent);\n"
            "intangible (important but not urgent).\n\n"
            "Alias: akc add.",
            epilog="examples:\n"
            "  akc new\n"
            '  akc new --title "Check logs" -o Web --type expedite -p 0\n'
            '  akc new -y --title "Pay bill" --type fixed_date --due 24/12/2026 -c "Bill paid"',
            usage="akc new [<field flags>] [-y]")
    field_flags(s, editing=False)
    s.add_argument("-y", "--yes", action="store_true",
                   help="don't ask anything: missing fields take their default")

    s = add(sub, "edit", cmd_edit,
            "Without flags: open the task's .md file in vim. On save it's validated (title\n"
            "and acceptance criteria required, dates as YYYY-MM-DD, existing objective,\n"
            "not blocked when moving to doing). On error vim reopens with \"# ERROR:\" on top.\n"
            ":cq cancels.\n\n"
            "With field flags: change only those fields, without vim, same rules.",
            "examples:\n"
            "  akc edit a12\n"
            "  akc edit a12 -p 1 --due 24/12/2026\n"
            '  akc edit a12 --title "New title" --labels bug,prod\n'
            '  akc edit a12 --blocked-by a7\n'
            '  akc edit a12 --due "" --blocked-by ""',
            usage="akc edit <id> [<field flags>]")
    s.add_argument("id", metavar="<id>", help=ID_HELP)
    field_flags(s, editing=True)

    s = add(sub, "show", cmd_show, "Print the task's markdown file.", "example:\n  akc show a12")
    s.add_argument("id", metavar="<id>", help=ID_HELP)

    s = add(sub, "mv", cmd_mv,
            f"Change a task's status to one of: {', '.join(STATUSES)}.\n"
            "A blocked task (blocked_by an unfinished task) can't move to doing.",
            "examples:\n  akc mv a12 refine\n  akc mv a12 backlog")
    s.add_argument("id", metavar="<id>", help=ID_HELP)
    s.add_argument("status", metavar="<status>", help=", ".join(STATUSES))

    s = add(sub, "archive", cmd_archive,
            "Archive tasks: they disappear from every listing; the file is never deleted.",
            "example:\n  akc archive a12")
    ids(s, True)
    s = add(sub, "unarchive", cmd_unarchive, "Bring archived tasks back.", "example:\n  akc unarchive a12")
    ids(s, True)

    s = add(sub, "metrics", cmd_metrics,
            "Cumulative flow diagram: for each day, how many tasks were in each status\n"
            "(bottom to top: done █, doing ▚, refined ╱, backlog ·). A band that keeps\n"
            "growing is where work piles up. Default: every active objective.",
            "examples:\n  akc metrics\n  akc metrics -d 30 -W 120 -H 20\n  akc metrics -o Web")
    s.add_argument("-d", "--days", type=int, metavar="<days>", help="days to show")
    s.add_argument("-W", "--width", type=int, default=80, metavar="<width>", help="width (default 80)")
    s.add_argument("-H", "--height", type=int, default=15, metavar="<height>", help="height (default 15)")
    s.add_argument("-o", "--objective", metavar="<objective>", help="only this objective")

    # objectives
    op = add(sub, "objective", cmd_objective_ls, OBJECTIVE_HELP, OBJECTIVE_EXAMPLES,
             usage="akc objective [<subcommand>] [<args>]", aliases=["obj"])
    op.add_argument("-a", "--all", action="store_true", help=argparse.SUPPRESS)
    listing_flags(op, objective=False)
    osub = op.add_subparsers(metavar="<subcommand>", help=argparse.SUPPRESS, prog="akc objective")
    s = add(osub, "ls", cmd_objective_ls, "List objectives: id  name  priority  state  rot.",
            "examples:\n  akc objective ls\n  akc objective ls -a")
    s.add_argument("-a", "--all", action="store_true", help="include closed objectives")
    listing_flags(s, objective=False)
    s = add(osub, "tasks", cmd_objective_tasks,
            "List one objective's tasks, grouped by status (done ones only with -a).\n"
            "Columns: ID  TASK  STATUS  OBJECTIVE  ROT. Same as akc ls -o <objective>.",
            "examples:\n  akc objective tasks 2\n  akc obj tasks Web -s doing\n"
            "  akc obj tasks 2 -a --page 2")
    s.add_argument("ref", metavar="<objective>", help=OBJ_HELP)
    s.add_argument("-s", "--status", metavar="<status>", help=f"only this status: {', '.join(STATUSES)}")
    s.add_argument("-a", "--all", action="store_true", help="include done tasks")
    listing_flags(s, objective=False)
    s = add(osub, "add", cmd_objective_add, "Create an objective.",
            'example:\n  akc objective add Web "Rebuild the website" -p 1 -r "more clients"')
    s.add_argument("name", metavar="<name>", help="objective name")
    s.add_argument("description", metavar="<description>", help="description (required; quote it)")
    s.add_argument("-p", "--priority", type=priority_arg, default=3, metavar="<0-5>",
                   help="priority: 0 = highest … 5 = lowest (default 3)")
    s.add_argument("-r", "--reason", metavar="<reason>", help="motivation, the \"why\" (optional)")
    for action, text in (
        ("pause", "Switch an objective off: it stops counting as active and stops rotting;\n"
                  "its tasks stay and can still be edited."),
        ("resume", "Switch a paused objective back on."),
        ("close", "Close an objective: it's hidden together with its tasks (nothing is deleted)."),
        ("reopen", "Reopen a closed objective."),
        ("delete", "Hide an objective everywhere (nothing is deleted from disk)."),
    ):
        s = add(osub, action, cmd_objective_state, text,
                f"examples:\n  akc objective {action} 2\n  akc objective {action} Web")
        s.add_argument("name", metavar="<objective>", help=OBJ_HELP)
        s.set_defaults(action=action)
    s = add(osub, "priority", cmd_objective_priority, "Change an objective's priority.",
            "examples:\n  akc objective priority 2 0\n  akc objective priority Web 0")
    s.add_argument("name", metavar="<objective>", help=OBJ_HELP)
    s.add_argument("priority", type=priority_arg, metavar="<0-5>", help="0 = highest … 5 = lowest")

    # repetitive
    rp = add(sub, "repetitive", cmd_repetitive_ls, REPETITIVE_HELP, REPETITIVE_EXAMPLES,
             usage="akc repetitive [<subcommand>] [<args>]")
    listing_flags(rp, objective=False)
    rsub = rp.add_subparsers(metavar="<subcommand>", help=argparse.SUPPRESS, prog="akc repetitive")
    s = add(rsub, "ls", cmd_repetitive_ls, "List repetitive tasks, most urgent first.",
            "examples:\n  akc repetitive ls\n  akc repetitive ls --page 2")
    listing_flags(s, objective=False)
    s = add(rsub, "add", cmd_repetitive_add, "Add a repetitive task.",
            'example:\n  akc repetitive add "Clean bathroom" 14')
    s.add_argument("name", metavar="<name>", help="name (quote it if it has spaces)")
    s.add_argument("days", type=int, metavar="<days>", help="it must be done every <days> days")
    s = add(rsub, "done", cmd_repetitive_done, "Mark repetitive tasks as done today (or on --date).",
            "examples:\n  akc repetitive done 3\n  akc repetitive done 3 4 --date 01/12/2026")
    ids(s, True, "repetitive task id (the number on the left of akc repetitive)")
    s.add_argument("--date", metavar="<dd/mm/yyyy>", help="when it was done (default: today)")
    s = add(rsub, "rm", cmd_repetitive_rm, "Remove repetitive tasks.", "example:\n  akc repetitive rm 3")
    ids(s, True, "repetitive task id (the number on the left of akc repetitive)")

    # settings
    sp = add(sub, "settings", cmd_settings_ls,
             "Without a subcommand: show the settings as key=value (and where the log is).\n\n"
             "Subcommands:\n"
             "  (none), ls                  show the settings\n"
             "  set <key> <value>           change a setting\n\n" + SETTINGS_KEYS,
             "examples:\n  akc settings\n  akc settings set tasks_dir ~/MEGA/KanbanTasks",
             usage="akc settings [<subcommand>] [<args>]")
    ssub = sp.add_subparsers(metavar="<subcommand>", help=argparse.SUPPRESS, prog="akc settings")
    add(ssub, "ls", cmd_settings_ls, "Show the settings.")
    s = add(ssub, "set", cmd_settings_set, "Change a setting.\n\n" + SETTINGS_KEYS,
            "example:\n  akc settings set tasks_dir ~/MEGA/KanbanTasks")
    s.add_argument("key", metavar="<key>", help="setting name (see the list above)")
    s.add_argument("value", metavar="<value>", help="new value")

    s = add(sub, "help", None, "Show the general help, or a command's help.",
            "examples:\n  akc help\n  akc help objective\n  akc help repetitive")
    s.add_argument("topic", nargs="?", metavar="<command>", help="command to explain")
    return p


def print_help(parser: argparse.ArgumentParser, topic: str | None) -> int:
    if not topic:
        parser.print_help()
        return 0
    subparsers = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    if topic not in subparsers.choices:
        warn(f"error: unknown command: {topic}")
        return 1
    subparsers.choices[topic].print_help()
    return 0


def setup_logging() -> None:
    """Log en ~/.akc/akc.log (rota a los 512 KB). Si no se puede escribir,
    se sigue sin log: el log nunca debe impedir trabajar."""
    logger = logging.getLogger("akc")
    for h in list(logger.handlers):
        logger.removeHandler(h)
        h.close()
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        config.LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = logging.handlers.RotatingFileHandler(
            config.LOG_PATH, maxBytes=512 * 1024, backupCount=1, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    except OSError:
        handler = logging.NullHandler()
    logger.addHandler(handler)


class Parser(argparse.ArgumentParser):
    """argparse con los errores de uso en rojo."""

    def error(self, message: str):
        self.print_usage(sys.stderr)
        log.warning("bad usage: %s", message)
        self.exit(2, red(f"{self.prog}: error: {message}") + "\n")


TASK_REF = re.compile(r"[a-zA-Z][0-9]{1,3}")


def with_move(args: list[str]) -> list[str]:
    """«akc a12 doing» es «akc move a12 doing»: si lo primero que no es una
    opción global es un id de tarea, se le pone delante «move»."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] == "--tasks-dir" else 1
    if i < len(args) and TASK_REF.fullmatch(args[i]):
        return args[:i] + ["move"] + args[i:]
    return args


def main(argv: list[str] | None = None) -> int:
    setup_logging()
    args = with_move(sys.argv[1:] if argv is None else list(argv))
    log.info("akc %s %s", __version__, " ".join(args))
    try:
        # Edición de línea en las preguntas: el retroceso borra caracteres
        # enteros (á, ñ…), no medio carácter.
        import readline  # noqa: F401
    except ImportError:
        pass
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(errors="replace")
    parser = build_parser()
    a = parser.parse_args(args)
    if a.cmd == "help":
        return print_help(parser, a.topic)
    if not getattr(a, "func", None):
        parser.print_help()
        return 0
    try:
        board = Board(config.get_tasks_dir(a.tasks_dir))
        for path in board.broken:
            warn(f"warning: can't read {path.name}, skipped (details in {config.LOG_PATH})")
        if board.renumbered:
            print(f"(gave new ids to {board.renumbered} task(s): a letter and a number)", file=sys.stderr)
        if board.renumbered_objectives:
            print(f"(gave numeric ids to {board.renumbered_objectives} objective(s))",
                  file=sys.stderr)
        a.func(board, a)
    except (Error, TaskNotFound, AmbiguousTask, DataError) as exc:
        warn(f"error: {exc}")
        return 1
    except KeyboardInterrupt:
        print()
        return 130
    except Exception as exc:  # nada debe acabar en un traceback: al log y en rojo
        log.exception("unexpected failure")
        print(red(f"error: {exc} (details in {config.LOG_PATH})"), file=sys.stderr)
        return 1
    return 0


def run() -> None:
    sys.exit(main())
