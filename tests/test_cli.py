from __future__ import annotations

import io
import json
import random
import stat
import string
import sys
import textwrap
from datetime import date, datetime
from pathlib import Path

import pytest

from fixture_board import NUMERIC_ID, write_board

from akc import cli, frontmatter
from akc.board import MAX_TASK_SEQ, Board, is_task_id, task_id_from_seq, task_seq
from akc.models import ServiceClass, Status

# Orden que da el código ORIGINAL de la TUI (KanbanApp._panel_tasks /
# _sort_for_panels) sobre fixture_board — comprobado ejecutando la TUI con los
# ids antiguos; aquí se traducen a los numéricos.
_TUI_REFINE = ["b0000005", "b0000012", "b0000013", "b0000002", "b0000010", "b0000011",
               "b0000004", "b0000003", "b0000009", "b0000001", "b0000006"]
_TUI_BATCH = ["r0000002", "r0000007", "r0000001", "r0000004", "r0000005", "r0000003"]
_TUI_WORK = ["p0000003", "p0000001", "p0000002"]
REFINE = [NUMERIC_ID[i] for i in _TUI_REFINE]
BATCH = [NUMERIC_ID[i] for i in _TUI_BATCH]
WORK = [NUMERIC_ID[i] for i in _TUI_WORK]
N = NUMERIC_ID  # N["r0000001"] → id numérico de esa tarea


@pytest.fixture
def d(tmp_path) -> Path:
    return write_board(tmp_path / "tasks")


def akc(d: Path, *args: str) -> int:
    return cli.main(["--tasks-dir", str(d), *args])


def first_column(out: str) -> list[str]:
    """Ids de un listado (sin la cabecera ni la línea de página)."""
    lines = out.strip().splitlines()
    assert lines[0].split()[:2] == ["ID", "TAREA"]
    return [l.split()[0] for l in lines[1:] if not l.startswith("página ")]


# ── orden ────────────────────────────────────────────────────────────────


def test_panel_order_matches_tui(d):
    b = Board(d)
    assert [t.id for t in b.panel_tasks(Status.BACKLOG)] == REFINE
    assert [t.id for t in b.panel_tasks(Status.REFINED)] == BATCH
    assert [t.id for t in b.doing_tasks()] == WORK


def test_listings_use_panel_order(d, capsys):
    for cmd, expected in (("refine", REFINE), ("todo", BATCH), ("doing", WORK)):
        akc(d, cmd)
        assert first_column(capsys.readouterr().out) == expected


def test_listing_table_has_fixed_columns(d, capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "120")
    akc(d, "refine")
    lines = capsys.readouterr().out.splitlines()
    header = lines[0]
    assert header.split() == ["ID", "TAREA", "OBJETIVO", "PODREDUMBRE"]
    col = header.index("OBJETIVO")
    for line in lines[1:]:
        assert line[col - 2 : col] == "  " and line[col] != " "  # misma columna
    infra = next(l for l in lines if "infra con fecha" in l)
    assert infra[col:].startswith("Infra") and "%" in infra


def test_pagination(d, capsys):
    akc(d, "refine", "--per-page", "5")
    out = capsys.readouterr().out.splitlines()
    assert first_column("\n".join(out)) == REFINE[:5]
    assert out[-1] == f"página 1/3 · {len(REFINE)} tareas · siguiente: --page 2"
    akc(d, "refine", "--per-page", "5", "--page", "3")
    out = capsys.readouterr().out
    assert first_column(out) == REFINE[10:]
    assert out.strip().splitlines()[-1] == f"página 3/3 · {len(REFINE)} tareas"
    assert akc(d, "refine", "--page", "9") == 1


def test_listing_by_objective_keeps_order(d, capsys):
    akc(d, "refine", "-o", "web")
    ids = first_column(capsys.readouterr().out)
    assert ids == [i for i in REFINE if Board(d).find_task(i).objective == "Web"]
    akc(d, "ls", "-o", "infra")
    assert all(" Infra " in l for l in capsys.readouterr().out.splitlines()[1:])


def test_aliases_obj_and_add(d, capsys):
    assert akc(d, "obj") == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0].split() == ["ID", "OBJETIVO", "PRIORIDAD", "ESTADO", "PODREDUMBRE"]
    assert akc(d, "obj", "pause", "Web") == 0
    assert akc(d, "add", "-y", "--title", "X", "-c", "ok") == 0


def test_order_same_with_old_hex_ids(tmp_path):
    """Con los ids de la TUI se renumeran, pero el orden es el mismo."""
    b = Board(write_board(tmp_path / "t", numeric=False))
    assert b.renumbered == len(N)
    titles = [t.title for t in b.panel_tasks(Status.BACKLOG)]
    expected = [Board(write_board(tmp_path / "n")).find_task(i).title for i in REFINE]
    assert titles == expected


# ── ids incrementales ────────────────────────────────────────────────────


def test_migration_gives_letter_ids_and_updates_blocked_by(tmp_path):
    d = write_board(tmp_path / "t", numeric=False)
    b = Board(d)
    ids = [t.id for t in b.all_tasks]
    assert all(is_task_id(i) for i in ids) and len(set(ids)) == len(ids)
    blocked = next(t for t in b.tasks if t.title == "libro bloqueada")
    blocker = next(t for t in b.tasks if t.title == "libro refinada")
    assert blocked.blocked_by == blocker.id
    assert Board(d).renumbered == 0  # solo la primera vez


def test_old_numeric_ids_keep_their_number(d):
    # los ids numéricos de la versión anterior: 12 → a12, 1000 → b1
    for f in d.glob("*.md"):
        text = f.read_text()
        for old, new in (("id: a", "id: "), ("blocked_by: a", "blocked_by: ")):
            text = text.replace(old, new)
        f.write_text(text)
    b = Board(d)
    assert b.renumbered == len(N)
    assert [t.id for t in b.panel_tasks(Status.BACKLOG)] == REFINE
    assert task_id_from_seq(1000) == "b1" and task_seq("b1") == 1000
    assert task_id_from_seq(MAX_TASK_SEQ) == "z999" and MAX_TASK_SEQ == 25974


def test_new_tui_task_gets_next_id(d):
    (d / "x.md").write_text("---\nid: abcdef12\ntitle: de la TUI\nobjective: Web\n---\n\nx\n")
    b = Board(d)
    assert b.renumbered == 1
    assert b.find_task(f"a{len(N) + 1}").title == "de la TUI"


def test_ids_are_exact_and_case_insensitive(d, capsys):
    assert akc(d, "show", "a9") == 0
    assert akc(d, "show", "A9") == 0
    assert akc(d, "show", "9") == 1 and akc(d, "show", "a") == 1


# ── flujo ────────────────────────────────────────────────────────────────


def test_refine_only_lists_and_old_commands_are_gone(d):
    for args in (["refine", REFINE[0]], ["batch"], ["work"]):
        with pytest.raises(SystemExit):
            akc(d, *args)


def test_todo_moves_from_refine(d, capsys):
    assert akc(d, "todo", REFINE[2], REFINE[0]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"{i}  todo  {Board(d).find_task(i).title}" for i in (REFINE[0], REFINE[2])]
    b = Board(d)
    for tid in (REFINE[0], REFINE[2]):
        assert b.find_task(tid).status == Status.REFINED
        assert b.find_task(tid).refined_at == date.today()


def test_moves_only_from_previous_column(d, capsys):
    assert akc(d, "todo", N["r0000001"]) == 1  # ya está en todo
    assert f"{N['r0000001']} (todo) no está en «akc refine»" in capsys.readouterr().err
    assert akc(d, "doing", REFINE[0]) == 1  # está en refine, no en todo
    assert akc(d, "done", BATCH[0]) == 1  # está en todo, no en doing
    # si una falla no se mueve ninguna
    assert akc(d, "todo", REFINE[0], N["r0000001"]) == 1
    assert Board(d).find_task(REFINE[0]).status == Status.BACKLOG


def test_doing_has_no_wip_limit(d, capsys):
    assert akc(d, "doing", *BATCH) == 0  # ya hay 3 en curso: sin límite entran todas
    assert capsys.readouterr().out.splitlines() == [
        f"{i}  doing  {Board(d).find_task(i).title}" for i in BATCH]  # en el orden de todo
    assert all(Board(d).find_task(i).status == Status.DOING for i in BATCH)


def test_done_moves_from_doing_and_lists(d, capsys):
    assert akc(d, "done", WORK[0], WORK[1]) == 0
    b = Board(d)
    assert b.find_task(WORK[0]).status == Status.DONE
    assert b.find_task(WORK[0]).completed_at == date.today()
    capsys.readouterr()
    assert akc(d, "done") == 0
    listed = first_column(capsys.readouterr().out)
    assert set(listed[:2]) == {WORK[0], WORK[1]}  # las de hoy primero


def test_status_todo_name(d, capsys):
    assert akc(d, "mv", REFINE[0], "todo") == 0
    assert Board(d).find_task(REFINE[0]).status == Status.REFINED
    capsys.readouterr()
    akc(d, "ls", "-s", "todo")
    assert all(" todo " in l for l in capsys.readouterr().out.splitlines()[1:])


def test_mv_blocked_refused(d, capsys):
    assert akc(d, "mv", N["b0000008"], "doing") == 1
    assert "bloqueada por" in capsys.readouterr().err


# ── objetivos y repetitivas ──────────────────────────────────────────────


def test_objective_commands(d, capsys):
    # sin tope de objetivos activos (el fixture ya tiene 5)
    assert akc(d, "objective", "add", "Nuevo", "Una descripción", "-p", "1") == 0
    capsys.readouterr()
    assert akc(d, "objective", "pause", "Web") == 0
    assert akc(d, "objective", "priority", "infra", "0") == 0
    akc(d, "objective")
    out = capsys.readouterr().out
    lines = out.splitlines()[2:]
    assert lines[0].split() == ["ID", "OBJETIVO", "PRIORIDAD", "ESTADO", "PODREDUMBRE"]
    rows = {l.split()[1]: l.split()[:1] + l.split()[2:5] for l in lines[1:]}
    assert rows["Web"] == [OBJ_ID["Web"], "P0", "apagado", "-"]
    assert rows["Infra"][:3] == [OBJ_ID["Infra"], "P0", "activo"] and rows["Infra"][3].endswith("%")
    assert rows["Nuevo"][:3] == ["7", "P1", "activo"]  # siguiente número libre


# Ids que la migración da a los objetivos del fixture (por fecha de creación).
OBJ_ID = {"Infra": "1", "Gemelo": "2", "Web": "3", "Apagado": "4", "Libro": "5", "Salud": "6"}


def test_objective_ids_migrated(d, capsys):
    assert akc(d, "objective") == 0
    assert "ids numéricos a 6 objetivo(s)" in capsys.readouterr().err
    data = json.loads((d / "objectives.json").read_text())
    assert {o["name"]: o["id"] for o in data} == OBJ_ID
    assert akc(d, "objective") == 0
    assert "objetivo" not in capsys.readouterr().err  # solo la primera vez
    # el id vale donde se pide un objetivo, y nunca como prefijo de otro
    assert akc(d, "objective", "priority", OBJ_ID["Salud"], "2") == 0
    assert Board(d).find_objective("Salud").priority == 2
    assert akc(d, "refine", "-o", OBJ_ID["Web"]) == 0
    ids = [l.split()[0] for l in capsys.readouterr().out.splitlines()[2:]]
    assert ids == [i for i in REFINE if Board(d).find_task(i).objective == "Web"]


def test_objective_tasks(d, capsys):
    akc(d, "objective")
    capsys.readouterr()
    assert akc(d, "objective", "tasks", OBJ_ID["Web"]) == 0
    by_id = capsys.readouterr().out
    assert akc(d, "ls", "-o", "Web") == 0
    assert capsys.readouterr().out == by_id
    rows = by_id.splitlines()
    assert rows[0].split()[:3] == ["ID", "TAREA", "ESTADO"]
    assert all(" Web " in r for r in rows[1:])
    # paginación y filtro de estado
    assert akc(d, "obj", "tasks", "web", "--per-page", "2") == 0
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 4 and out[-1].startswith("página 1/")
    assert out[1:3] == rows[1:3]
    assert akc(d, "obj", "tasks", "Web", "--per-page", "2", "--page", "2") == 0
    assert capsys.readouterr().out.splitlines()[1:3] == rows[3:5]
    assert akc(d, "obj", "tasks", "Web", "-s", "backlog") == 0
    assert all(" backlog " in r for r in capsys.readouterr().out.splitlines()[1:])
    assert akc(d, "obj", "tasks", "99") == 1
    assert "No hay ningún objetivo" in capsys.readouterr().err


def test_default_tasks_dir_is_akc_home(tmp_path, monkeypatch):
    from akc import config
    monkeypatch.delenv("AKC_TASKS_DIR", raising=False)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "akc" / "config.json")
    monkeypatch.setattr(config, "DEFAULT_TASKS_DIR", tmp_path / "akc" / "tasks")
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".local" / "bin" / "KanbanTasks").mkdir(parents=True)  # la de la TUI
    assert config.get_tasks_dir() == tmp_path / "akc" / "tasks"
    config.save_tasks_dir(tmp_path / "otra")
    assert config.get_tasks_dir() == tmp_path / "otra"
    monkeypatch.setenv("AKC_TASKS_DIR", str(tmp_path / "env"))
    assert config.get_tasks_dir() == tmp_path / "env"


def test_repetitive_commands(d, capsys):
    (d / "recurring.json").write_text(json.dumps([
        {"id": "54fb9caa", "name": "Limpiar baño", "interval_days": 14,
         "last_done": "2026-11-13", "created_at": "2026-11-01"},
    ]))
    assert akc(d, "repetitive", "add", "Regar", "3") == 0
    assert akc(d, "repetitive", "done", "2", "--date", "01/12/2026") == 0
    capsys.readouterr()
    akc(d, "repetitive")
    lines = capsys.readouterr().out.splitlines()
    # la antigua recibe el id 1; la más urgente primero
    assert [l.split() for l in lines] == [
        ["ID", "NOMBRE", "VENCE", "CADA"],
        ["1", "Limpiar", "baño", "27/11/2026", "14", "días"],
        ["2", "Regar", "04/12/2026", "3", "días"],
    ]
    assert akc(d, "repetitive", "rm", "1") == 0


# ── crear y editar ───────────────────────────────────────────────────────


def _fake_editor(tmp_path: Path, monkeypatch, script: str) -> None:
    path = tmp_path / "fake_editor.py"
    path.write_text(textwrap.dedent(script))
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("AKC_EDITOR", f"{sys.executable} {path}")


FILL_BODY = """
    import sys
    p = sys.argv[1]
    s = open(p).read()
    s = s.replace('## Criterio de aceptación\\n', 'La descripción.\\n\\n## Criterio de aceptación\\n\\nPasan en CI.')
    open(p, 'w').write(s)
"""


def test_new_asks_fields_then_vim(d, tmp_path, monkeypatch, capsys):
    _fake_editor(tmp_path, monkeypatch, FILL_BODY)
    # título, objetivo, tipo, prioridad (mal y luego bien), fecha (mal, bien), etiquetas, estado
    answers = ["Escribir tests", "infra", "fixed_date", "9", "1", "", "32/01/2027",
               "24/12/2027", "qa, ci", ""]
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n".join(answers) + "\n"))
    assert akc(d, "new") == 0
    out = capsys.readouterr().out
    assert "Tipo (standard, fixed_date, expedite, intangible) [standard]:" in out
    assert "Objetivo (Web, Libro, Infra, Gemelo, Salud, Apagado)" in out
    assert "Fecha límite (DD/MM/AAAA, obligatoria):" in out
    assert "un número del 0 al 5" in out and "formato DD/MM/AAAA" in out
    t = Board(d).find_task(f"a{len(N) + 1}")
    assert (t.title, t.objective, t.service_class, t.priority) == ("Escribir tests", "Infra", ServiceClass.FIXED_DATE, 1)
    assert t.due_date == date(2027, 12, 24) and t.labels == ["qa", "ci"]
    assert t.description == "La descripción." and t.acceptance_criteria == "Pasan en CI."
    assert t.status == Status.BACKLOG


def test_new_reasks_after_invalid_characters(d, tmp_path, monkeypatch, capsys):
    _fake_editor(tmp_path, monkeypatch, FILL_BODY)
    # un carácter borrado a medias llega como \ufffd: se vuelve a preguntar
    answers = ["Tarea", "web", "standard", "3", "\ufffd", "", "", ""]
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n".join(answers) + "\n"))
    assert akc(d, "new") == 0
    assert "carácter no válido" in capsys.readouterr().out
    assert Board(d).find_task(f"a{len(N) + 1}").due_date is None


def test_new_cancelled_in_vim(d, tmp_path, monkeypatch):
    _fake_editor(tmp_path, monkeypatch, "import sys; sys.exit(1)\n")  # como :cq
    monkeypatch.setattr(sys, "stdin", io.StringIO("T\n\n\n\n\n\n\n"))
    before = len(list(d.glob("*.md")))
    assert akc(d, "new") == 0
    assert len(list(d.glob("*.md"))) == before


def test_edit_invalid_reopens_then_fixes(d, tmp_path, monkeypatch):
    # 1ª vez: se deja sin criterio de aceptación → error; 2ª vez: se arregla.
    _fake_editor(tmp_path, monkeypatch, """
        import sys
        p = sys.argv[1]
        s = open(p).read()
        if '# ERROR' in s:
            s = s.replace('title: infra refinada', 'title: cambiada') + '\\nHecho cuando pase.\\n'
        else:
            s = s.split('## Criterio de aceptación')[0] + '## Criterio de aceptación\\n'

        open(p, 'w').write(s)
    """)
    tid = N["r0000001"]
    assert akc(d, "edit", tid) == 0
    t = Board(d).find_task(tid)
    assert t.title == "cambiada" and t.status == Status.REFINED
    assert "# ERROR" not in t.path.read_text()


def test_edit_with_flags_no_vim(d, monkeypatch):
    monkeypatch.setenv("AKC_EDITOR", "false")  # si se abriera vim, cancelaría
    tid = N["b0000001"]
    assert akc(d, "edit", tid, "--title", "Nuevo título", "-p", "0", "--due", "24/12/2027",
              "--labels", "bug, prod", "--type", "fixed_date", "-o", "infra",
              "--blocked-by", N["b0000003"], "-d", "Otra descripción") == 0
    t = Board(d).find_task(tid)
    assert (t.title, t.priority, t.due_date, t.labels) == ("Nuevo título", 0, date(2027, 12, 24), ["bug", "prod"])
    assert (t.service_class, t.objective, t.blocked_by) == (ServiceClass.FIXED_DATE, "Infra", N["b0000003"])
    assert t.description == "Otra descripción"
    assert t.acceptance_criteria  # lo que no se toca se conserva
    # quitar fecha de una fixed_date no se permite; quitar el bloqueo sí
    assert akc(d, "edit", tid, "--due", "") == 1
    assert akc(d, "edit", tid, "--blocked-by", "") == 0
    assert Board(d).find_task(tid).blocked_by == ""


def test_edit_flags_check_rules(d, capsys):
    assert akc(d, "edit", N["b0000008"], "-s", "doing") == 1  # bloqueada
    assert "bloqueada por" in capsys.readouterr().err
    assert Board(d).find_task(N["b0000008"]).status == Status.BACKLOG
    assert akc(d, "edit", N["b0000001"], "--blocked-by", N["r0000003"]) == 1  # otro objetivo
    with pytest.raises(SystemExit):
        akc(d, "edit", N["b0000001"], "-p", "9")
    assert "invalid priority" in capsys.readouterr().err


def test_new_with_flags(d, monkeypatch, capsys):
    monkeypatch.setenv("AKC_EDITOR", "false")
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))  # no debe preguntar nada
    assert akc(d, "new", "-y", "--title", "Pagar luz", "--type", "fixed_date",
              "--due", "24/12/2027", "-o", "salud", "-c", "Recibo pagado") == 0
    t = Board(d).find_task(f"a{len(N) + 1}")
    assert (t.title, t.objective, t.due_date, t.priority) == ("Pagar luz", "Salud", date(2027, 12, 24), 3)
    assert t.acceptance_criteria == "Recibo pagado" and t.status == Status.BACKLOG
    assert akc(d, "new", "-y", "--title", "Sin fecha", "--type", "fixed_date", "-c", "x") == 1


def test_new_flags_skip_only_those_questions(d, tmp_path, monkeypatch, capsys):
    _fake_editor(tmp_path, monkeypatch, FILL_BODY)
    # solo se preguntan prioridad, fecha, etiquetas y estado
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n\n\n\n"))
    assert akc(d, "new", "--title", "Con flags", "-o", "web", "--type", "intangible") == 0
    out = capsys.readouterr().out
    assert "Título" not in out and "Objetivo" not in out and "Tipo" not in out
    assert "Prioridad" in out and "Estado" in out
    t = Board(d).find_task(f"a{len(N) + 1}")
    assert (t.objective, t.service_class, t.acceptance_criteria) == ("Web", ServiceClass.INTANGIBLE, "Pasan en CI.")


def test_metrics_plain(d, capsys):
    assert akc(d, "metrics", "-W", "60", "-H", "8") == 0
    out = capsys.readouterr().out
    assert "█" in out and "\x1b[" not in out


def test_help_explains_ids(capsys):
    with pytest.raises(SystemExit):
        cli.main(["done", "-h"])
    out = capsys.readouterr().out
    assert out.startswith("usage: akc done [-h]")
    assert "[<id> ...]" in out and "id of a task in the doing list (akc doing)" in out


def test_help_command_and_group_helps(capsys):
    assert cli.main(["help", "objective"]) == 0
    out = capsys.readouterr().out
    assert "usage: akc objective [<subcommand>] [<args>]" in out
    assert "priority <objective> <0-5>" in out and "tasks <objective>" in out
    assert cli.main(["help", "repetitive"]) == 0
    assert "add <name> <days>" in capsys.readouterr().out
    assert cli.main(["help", "nope"]) == 1


# ── cabecera sin PyYAML (compatible con lo que escribe/lee la TUI) ───────


def test_frontmatter_compatible_with_pyyaml():
    yaml = pytest.importorskip("yaml")
    random.seed(7)
    alphabet = string.ascii_letters + string.digits + " :#-'\",[]{}!&*?|>%@`.ñáé_\\/()¿¡"
    for i in range(1500):
        v = "".join(random.choice(alphabet) for _ in range(random.randint(0, 160)))
        meta = {"id": str(i), "title": v, "labels": [v[:15], "bug"], "due_date": date(2026, 12, 24),
                "created_at": datetime(2026, 10, 8, 9, 15), "blocked_by": v[:8], "planned": False,
                "completed_at": None}
        ours = frontmatter.dump(meta)
        assert yaml.safe_load(ours) == meta, v  # la TUI lee lo que escribimos
        assert frontmatter.parse(ours) == meta, v
        theirs = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True)
        assert frontmatter.parse(theirs) == meta, v  # leemos lo que escribe la TUI


# ── resiliencia, log y errores en rojo ──────────────────────────────────


def test_broken_task_is_skipped_and_logged(d, capsys):
    from akc import config
    (d / "rota.md").write_bytes(b"---\nid: a999\ntitle: \xff\xfe\n---\n")
    (d / "rota2.md").write_text("---\ncreated_at: 2026-99-99\nid: a998\n---\n\nx\n")
    assert akc(d, "refine") == 0
    out, err = capsys.readouterr()
    assert first_column(out) == REFINE  # el resto se carga igual
    assert "no se puede leer rota.md" in err and "no se puede leer rota2.md" in err
    log = config.LOG_PATH.read_text()
    assert "no se pudo cargar la tarea" in log and "rota.md" in log
    assert (d / "rota.md").read_bytes().startswith(b"---\nid: a999")  # no se toca


def test_broken_objectives_file_is_not_overwritten(d, capsys):
    (d / "objectives.json").write_text("[{roto")
    assert akc(d, "objective", "add", "X", "y") == 1
    assert "no se puede leer" in capsys.readouterr().err
    assert (d / "objectives.json").read_text() == "[{roto"


def test_unexpected_error_is_red_logged_and_no_traceback(d, capsys, monkeypatch):
    from akc import config
    monkeypatch.setattr(cli, "cmd_refine", lambda b, a: 1 / 0)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True, raising=False)
    assert akc(d, "refine") == 1
    err = capsys.readouterr().err
    assert "\x1b[31merror: division by zero" in err and "Traceback" not in err
    assert "ZeroDivisionError" in config.LOG_PATH.read_text()


def test_move_errors_are_red_on_a_terminal(d, capsys, monkeypatch):
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True, raising=False)
    assert akc(d, "doing", REFINE[0]) == 1
    assert "\x1b[31merror: la tarea" in capsys.readouterr().err
    monkeypatch.setenv("NO_COLOR", "1")
    assert akc(d, "doing", REFINE[0]) == 1
    err = capsys.readouterr().err
    assert "error: la tarea" in err and "\x1b[" not in err


def test_moves_are_logged(d):
    from akc import config
    assert akc(d, "todo", REFINE[0]) == 0
    assert f"tarea {REFINE[0]}: backlog → refined" in config.LOG_PATH.read_text()


def test_settings_only_tasks_dir(d, capsys):
    assert akc(d, "settings") == 0
    keys = [l.split("=")[0] for l in capsys.readouterr().out.splitlines()]
    assert keys == ["tasks_dir", "log"]
    assert akc(d, "settings", "set", "global_wip_limit", "2") == 1
