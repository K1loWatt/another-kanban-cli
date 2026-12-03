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


def body(out: str) -> list[str]:
    """Las filas de un listado: sin la cabecera y sin el pie de página."""
    lines = out.strip().splitlines()
    assert lines[-1].startswith("page "), lines[-1]
    return lines[1:-1]


def first_column(out: str) -> list[str]:
    """Ids de un listado (sin la cabecera ni la línea de página)."""
    lines = out.strip().splitlines()
    assert lines[0].split()[:2] == ["ID", "TASK"]
    return [l.split()[0] for l in lines[1:] if not l.startswith("page ")]


# ── orden ────────────────────────────────────────────────────────────────


def test_panel_order_matches_tui(d):
    b = Board(d)
    assert [t.id for t in b.panel_tasks(Status.BACKLOG)] == REFINE
    assert [t.id for t in b.panel_tasks(Status.REFINED)] == BATCH
    assert [t.id for t in b.doing_tasks()] == WORK


def test_listings_use_panel_order(d, capsys):
    for cmd, expected in (("backlog", REFINE), ("refined", BATCH), ("doing", WORK)):
        akc(d, cmd)
        assert first_column(capsys.readouterr().out) == expected


def test_listing_table_has_fixed_columns(d, capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "120")
    akc(d, "backlog")
    lines = capsys.readouterr().out.splitlines()
    header = lines[0]
    assert header.split() == ["ID", "TASK", "OBJECTIVE", "ROT"]
    col = header.index("OBJECTIVE")
    for line in lines[1:-1]:
        assert line[col - 2 : col] == "  " and line[col] != " "  # misma columna
    infra = next(l for l in lines if "infra con fecha" in l)
    assert infra[col:].startswith("Infra") and "%" in infra


def test_pagination(d, capsys):
    akc(d, "backlog", "--per-page", "5")
    out = capsys.readouterr().out.splitlines()
    assert first_column("\n".join(out)) == REFINE[:5]
    assert out[-1] == f"page 1/3 · {len(REFINE)} tasks · 2 more pages, next: --page 2"
    akc(d, "backlog", "--per-page", "5", "--page", "2")
    assert capsys.readouterr().out.splitlines()[-1] == (
        f"page 2/3 · {len(REFINE)} tasks · 1 more page, next: --page 3")
    akc(d, "backlog", "--per-page", "5", "--page", "3")
    out = capsys.readouterr().out
    assert first_column(out) == REFINE[10:]
    assert out.strip().splitlines()[-1] == f"page 3/3 · {len(REFINE)} tasks · last page"
    akc(d, "backlog")  # una sola página: también dice cuál y cuántas
    assert capsys.readouterr().out.splitlines()[-1] == f"page 1/1 · {len(REFINE)} tasks"
    assert akc(d, "backlog", "--page", "9") == 1


def test_listing_by_objective_keeps_order(d, capsys):
    akc(d, "backlog", "-o", "web")
    ids = first_column(capsys.readouterr().out)
    assert ids == [i for i in REFINE if Board(d).find_task(i).objective == "Web"]
    akc(d, "ls", "-o", "infra")
    assert all(" Infra " in l for l in body(capsys.readouterr().out))


def test_aliases_obj_and_add(d, capsys):
    assert akc(d, "obj") == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0].split() == ["ID", "OBJECTIVE", "PRIORITY", "STATE", "ROT"]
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


def test_old_commands_are_gone(d):
    for args in (["batch"], ["work"], ["todo"], ["refined", REFINE[0]], ["doing", REFINE[0]]):
        with pytest.raises(SystemExit):
            akc(d, *args)


def test_refine_moves_from_backlog_in_order(d, capsys):
    assert akc(d, REFINE[3], REFINE[0], REFINE[1], "refined") == 0
    assert capsys.readouterr().out.splitlines() == [
        f"{i}  refined  {Board(d).find_task(i).title}" for i in REFINE[:2] + [REFINE[3]]]
    b = Board(d)
    for tid in (REFINE[0], REFINE[1], REFINE[3]):
        assert b.find_task(tid).status == Status.REFINED  # en el archivo, como en la TUI
        assert b.find_task(tid).refined_at == date.today()
    assert akc(d, "backlog") == 0
    assert first_column(capsys.readouterr().out) == [REFINE[2]] + REFINE[4:]
    assert akc(d, "refine") == 0  # alias de refined
    assert set(first_column(capsys.readouterr().out)) == set(BATCH + REFINE[:2] + [REFINE[3]])


def test_moves_only_from_previous_column(d, capsys):
    assert akc(d, N["r0000001"], "refined") == 1  # ya está en refined
    assert f"task {N['r0000001']} (refined) is not in 'akc backlog'" in capsys.readouterr().err
    assert akc(d, REFINE[0], "doing") == 1  # está en backlog, no en refined
    assert f"task {REFINE[0]} (backlog) is not in 'akc refined'" in capsys.readouterr().err
    assert akc(d, BATCH[0], "done") == 1  # está en refined, no en doing
    # si una falla no se mueve ninguna
    assert akc(d, REFINE[0], N["r0000001"], "refined") == 1
    assert Board(d).find_task(REFINE[0]).status == Status.BACKLOG


def test_doing_moves_from_refine_without_wip_limit(d, capsys):
    assert akc(d, *BATCH, "doing") == 0  # ya hay 3 en curso: sin límite entran todas
    assert capsys.readouterr().out.splitlines() == [
        f"{i}  doing  {Board(d).find_task(i).title}" for i in BATCH]  # en el orden de refine
    assert all(Board(d).find_task(i).status == Status.DOING for i in BATCH)


def test_done_moves_from_doing_and_lists(d, capsys):
    assert akc(d, WORK[0], WORK[1], "done") == 0
    b = Board(d)
    assert b.find_task(WORK[0]).status == Status.DONE
    assert b.find_task(WORK[0]).completed_at == date.today()
    capsys.readouterr()
    assert akc(d, "done") == 0
    listed = first_column(capsys.readouterr().out)
    assert set(listed[:2]) == {WORK[0], WORK[1]}  # las de hoy primero


def test_status_names_and_prefixes(d, capsys):
    assert akc(d, "mv", REFINE[0], "r") == 0  # basta la inicial
    assert Board(d).find_task(REFINE[0]).status == Status.REFINED
    assert akc(d, "mv", REFINE[0], "refined") == 0
    assert akc(d, "mv", REFINE[0], "d") == 0  # d = doing
    assert Board(d).find_task(REFINE[0]).status == Status.DOING
    assert akc(d, "mv", REFINE[0], "o") == 0  # o = done (la d ya es de doing)
    assert Board(d).find_task(REFINE[0]).status == Status.DONE
    capsys.readouterr()
    assert akc(d, "mv", REFINE[0], "do") == 1  # principio de doing y de done
    assert "could be doing, done" in capsys.readouterr().err
    akc(d, "ls", "-s", "ref")
    assert all(" refined " in l for l in body(capsys.readouterr().out))
    assert akc(d, "edit", REFINE[1], "--type", "f", "--due", "24/12/2027", "-s", "b") == 0
    assert Board(d).find_task(REFINE[1]).service_class == ServiceClass.FIXED_DATE
    with pytest.raises(SystemExit):
        akc(d, "edit", REFINE[1], "--type", "x")


def test_mv_blocked_refused(d, capsys):
    assert akc(d, "mv", N["b0000008"], "doing") == 1
    assert "blocked by" in capsys.readouterr().err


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
    assert lines[0].split() == ["ID", "OBJECTIVE", "PRIORITY", "STATE", "ROT"]
    rows = {l.split()[1]: l.split()[:1] + l.split()[2:5] for l in lines[1:-1]}
    assert lines[-1] == "page 1/1 · 7 objectives"
    assert rows["Web"] == [OBJ_ID["Web"], "P0", "paused", "-"]
    assert rows["Infra"][:3] == [OBJ_ID["Infra"], "P0", "active"] and rows["Infra"][3].endswith("%")
    assert rows["Nuevo"][:3] == ["7", "P1", "active"]  # siguiente número libre


# Ids que la migración da a los objetivos del fixture (por fecha de creación).
OBJ_ID = {"Infra": "1", "Gemelo": "2", "Web": "3", "Apagado": "4", "Libro": "5", "Salud": "6"}


def test_objective_ids_migrated(d, capsys):
    assert akc(d, "objective") == 0
    assert "gave numeric ids to 6 objective(s)" in capsys.readouterr().err
    data = json.loads((d / "objectives.json").read_text())
    assert {o["name"]: o["id"] for o in data} == OBJ_ID
    assert akc(d, "objective") == 0
    assert "objective" not in capsys.readouterr().err  # solo la primera vez
    # el id vale donde se pide un objetivo, y nunca como prefijo de otro
    assert akc(d, "objective", "priority", OBJ_ID["Salud"], "2") == 0
    assert Board(d).find_objective("Salud").priority == 2
    assert akc(d, "backlog", "-o", OBJ_ID["Web"]) == 0
    ids = first_column("\n".join(capsys.readouterr().out.splitlines()[1:]))
    assert ids == [i for i in REFINE if Board(d).find_task(i).objective == "Web"]


def test_objective_tasks(d, capsys):
    akc(d, "objective")
    capsys.readouterr()
    assert akc(d, "objective", "tasks", OBJ_ID["Web"]) == 0
    by_id = capsys.readouterr().out
    assert akc(d, "ls", "-o", "Web") == 0
    assert capsys.readouterr().out == by_id
    rows = by_id.splitlines()
    assert rows[0].split()[:3] == ["ID", "TASK", "STATUS"]
    assert all(" Web " in r for r in body(by_id))
    # paginación y filtro de estado
    assert akc(d, "obj", "tasks", "web", "--per-page", "2") == 0
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 4 and out[-1].startswith("page 1/")
    assert out[1:3] == rows[1:3]
    assert akc(d, "obj", "tasks", "Web", "--per-page", "2", "--page", "2") == 0
    assert capsys.readouterr().out.splitlines()[1:3] == rows[3:5]
    assert akc(d, "obj", "tasks", "Web", "-s", "backlog") == 0
    assert all(" backlog " in r for r in body(capsys.readouterr().out))
    assert akc(d, "obj", "tasks", "99") == 1
    assert "no objective" in capsys.readouterr().err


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
        ["ID", "NAME", "DUE", "EVERY"],
        ["1", "Limpiar", "baño", "27/11/2026", "14", "days"],
        ["2", "Regar", "04/12/2026", "3", "days"],
        ["page", "1/1", "·", "2", "repetitive", "tasks"],
    ]
    akc(d, "repetitive", "--per-page", "1")
    assert capsys.readouterr().out.splitlines()[-1] == (
        "page 1/2 · 2 repetitive tasks · 1 more page, next: --page 2")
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
    # título, objetivo, tipo, prioridad (mal y luego bien), fecha (mal, bien), etiquetas,
    # bloqueada por, estado
    answers = ["Escribir tests", "i", "f", "9", "1", "", "32/01/2027",
               "24/12/2027", "qa, ci", "", ""]
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n".join(answers) + "\n"))
    assert akc(d, "new") == 0
    out = capsys.readouterr().out
    assert "Type (s)tandard, (f)ixed_date, (e)xpedite, (i)ntangible [standard]:" in out
    assert "Objective (W)eb, (L)ibro, (I)nfra, (G)emelo, (S)alud, (A)pagado [Web]:" in out
    assert "Status (b)acklog, (r)efined, (d)oing, d(o)ne [backlog]:" in out
    assert "Due date (dd/mm/yyyy, required):" in out
    assert "a number from 0 to 5" in out and "use dd/mm/yyyy" in out
    t = Board(d).find_task(f"a{len(N) + 1}")
    assert (t.title, t.objective, t.service_class, t.priority) == ("Escribir tests", "Infra", ServiceClass.FIXED_DATE, 1)
    assert t.due_date == date(2027, 12, 24) and t.labels == ["qa", "ci"]
    assert t.description == "La descripción." and t.acceptance_criteria == "Pasan en CI."
    assert t.status == Status.BACKLOG


def test_new_reasks_after_invalid_characters(d, tmp_path, monkeypatch, capsys):
    _fake_editor(tmp_path, monkeypatch, FILL_BODY)
    # un carácter borrado a medias llega como \ufffd: se vuelve a preguntar
    answers = ["Tarea", "web", "standard", "3", "\ufffd", "", "", "", ""]
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n".join(answers) + "\n"))
    assert akc(d, "new") == 0
    assert "invalid character" in capsys.readouterr().out
    assert Board(d).find_task(f"a{len(N) + 1}").due_date is None


def test_new_cancelled_in_vim(d, tmp_path, monkeypatch):
    _fake_editor(tmp_path, monkeypatch, "import sys; sys.exit(1)\n")  # como :cq
    monkeypatch.setattr(sys, "stdin", io.StringIO("T\n\n\n\n\n\n\n\n"))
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
    assert "blocked by" in capsys.readouterr().err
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
    # solo se preguntan prioridad, fecha, etiquetas, bloqueada por y estado
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n\n\n\n\n"))
    assert akc(d, "new", "--title", "Con flags", "-o", "web", "--type", "intangible") == 0
    out = capsys.readouterr().out
    assert "Title" not in out and "Objective" not in out and "Type" not in out
    assert "Priority" in out and "Status" in out and "Blocked by" in out
    t = Board(d).find_task(f"a{len(N) + 1}")
    assert (t.objective, t.service_class, t.acceptance_criteria) == ("Web", ServiceClass.INTANGIBLE, "Pasan en CI.")


def test_metrics_plain(d, capsys):
    assert akc(d, "metrics", "-W", "60", "-H", "8") == 0
    out = capsys.readouterr().out
    assert "█" in out and "\x1b[" not in out


def test_help_explains_ids(capsys):
    with pytest.raises(SystemExit):
        cli.main(["move", "-h"])
    out = capsys.readouterr().out
    assert out.startswith("usage: akc <id>... <status>")
    assert "from the doing list (akc doing)" in out and "letter and number" in out
    with pytest.raises(SystemExit):
        cli.main(["-h"])
    out = capsys.readouterr().out
    assert "<id>... doing" in out and "akc a12 a15 refined" in out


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
    assert akc(d, "backlog") == 0
    out, err = capsys.readouterr()
    assert first_column(out) == REFINE  # el resto se carga igual
    assert "can't read rota.md" in err and "can't read rota2.md" in err
    log = config.LOG_PATH.read_text()
    assert "could not load task" in log and "rota.md" in log
    assert (d / "rota.md").read_bytes().startswith(b"---\nid: a999")  # no se toca


def test_broken_objectives_file_is_not_overwritten(d, capsys):
    (d / "objectives.json").write_text("[{roto")
    assert akc(d, "objective", "add", "X", "y") == 1
    assert "can't read" in capsys.readouterr().err
    assert (d / "objectives.json").read_text() == "[{roto"


def test_unexpected_error_is_red_logged_and_no_traceback(d, capsys, monkeypatch):
    from akc import config
    monkeypatch.setattr(cli, "cmd_backlog", lambda b, a: 1 / 0)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True, raising=False)
    assert akc(d, "backlog") == 1
    err = capsys.readouterr().err
    assert "\x1b[31merror: division by zero" in err and "Traceback" not in err
    assert "ZeroDivisionError" in config.LOG_PATH.read_text()


def test_move_errors_are_red_on_a_terminal(d, capsys, monkeypatch):
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True, raising=False)
    assert akc(d, REFINE[0], "doing") == 1
    assert "\x1b[31merror: task" in capsys.readouterr().err
    monkeypatch.setenv("NO_COLOR", "1")
    assert akc(d, REFINE[0], "doing") == 1
    err = capsys.readouterr().err
    assert "error: task" in err and "\x1b[" not in err


def test_moves_are_logged(d):
    from akc import config
    assert akc(d, REFINE[0], "refined") == 0
    assert akc(d, REFINE[0], "doing") == 0
    log = config.LOG_PATH.read_text()
    assert f"task {REFINE[0]}: backlog → refined" in log
    assert f"task {REFINE[0]}: refined → doing" in log


def test_settings_only_tasks_dir(d, capsys):
    assert akc(d, "settings") == 0
    keys = [l.split("=")[0] for l in capsys.readouterr().out.splitlines()]
    assert keys == ["tasks_dir", "log"]
    assert akc(d, "settings", "set", "global_wip_limit", "2") == 1


def test_option_prefixes():
    assert cli.match_option("F", cli.TYPES) == "fixed_date"
    assert cli.match_option("fixed_date", cli.TYPES) == "fixed_date"
    with pytest.raises(ValueError, match="could be doing, done"):
        cli.match_option("do", cli.STATUSES)
    assert cli.match_option("d", cli.STATUSES) == "doing"
    assert cli.match_option("o", cli.STATUSES) == "done"
    # dos objetivos con la misma inicial: el segundo toma otra letra suya
    objs = ["Salud", "Sistema", "Web", "Webinar"]
    assert cli.option_hint(objs) == "(S)alud, S(i)stema, (W)eb, W(e)binar"
    assert [cli.match_option(x, objs) for x in ("s", "I", "w", "e")] == objs
    assert cli.match_option("sis", objs) == "Sistema" and cli.match_option("web", objs) == "Web"
    with pytest.raises(ValueError, match="choose one of"):
        cli.match_option("x", cli.TYPES)
    assert cli.option_hint(["aa", "a"]) == "(a)a, a"  # sin letra libre: el nombre entero


def test_new_ambiguous_answer_is_asked_again(d, tmp_path, monkeypatch, capsys):
    _fake_editor(tmp_path, monkeypatch, FILL_BODY)
    answers = ["T", "w", "s", "", "", "", "", "do", "d"]  # «do» es ambiguo: se repite
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n".join(answers) + "\n"))
    assert akc(d, "new") == 0
    assert "'do' could be doing, done" in capsys.readouterr().out
    assert Board(d).find_task(f"a{len(N) + 1}").status == Status.DOING


def test_vim_opens_task_copy_silently(d, tmp_path, monkeypatch):
    """vim recibe «silent edit <copia con el nombre de la tarea>»: sin el
    mensaje «"/tmp/.../tarea.md" 22L» al abrir."""
    calls = []
    monkeypatch.setenv("AKC_EDITOR", "vim")
    monkeypatch.setattr(cli.subprocess, "call", lambda cmd: calls.append(cmd) or 1)  # 1 = :cq
    t = Board(d).find_task(REFINE[0])
    assert akc(d, "edit", t.id) == 0
    cmd = calls[0]
    assert cmd[:2] == ["vim", "-c"] and cmd[2].startswith("silent edit ")
    assert cmd[2].endswith("/" + t.path.name) and len(cmd) == 3


def test_move_syntax(d, capsys):
    # akc <id>... <estado>: también con --tasks-dir delante, mayúsculas y «move»
    assert cli.with_move(["a12", "doing"]) == ["move", "a12", "doing"]
    assert cli.with_move(["--tasks-dir", "x", "A1", "d"]) == ["--tasks-dir", "x", "move", "A1", "d"]
    assert cli.with_move(["backlog"]) == ["backlog"]
    assert akc(d, REFINE[0].upper(), "r") == 0
    assert akc(d, "move", REFINE[0], "b") == 0  # de refined vuelve al backlog
    t = Board(d).find_task(REFINE[0])
    assert t.status == Status.BACKLOG and t.refined_at is None
    with pytest.raises(SystemExit):
        akc(d, REFINE[0])  # falta el estado


def test_new_asks_blocked_by_same_objective(d, tmp_path, monkeypatch, capsys):
    _fake_editor(tmp_path, monkeypatch, FILL_BODY)
    other = N["b0000003"]  # una tarea de Infra
    web = next(t.id for t in Board(d).tasks if t.objective == "Web" and t.status == Status.BACKLOG)
    # bloqueada por: inexistente, de otro objetivo y, por fin, una de Web (en mayúsculas)
    answers = ["Con bloqueo", "web", "s", "", "", "", "z999", other, web.upper(), ""]
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n".join(answers) + "\n"))
    assert akc(d, "new") == 0
    out = capsys.readouterr().out
    assert "Blocked by (id of a task in Web, empty = none):" in out
    assert "no task with id 'z999'" in out and f"{other} belongs to Infra" in out
    assert Board(d).find_task(f"a{len(N) + 1}").blocked_by == web


def test_edit_blocked_by_flag_and_vim(d, tmp_path, monkeypatch, capsys):
    tid, blocker = N["b0000001"], N["b0000002"]
    assert Board(d).find_task(tid).objective == Board(d).find_task(blocker).objective
    assert akc(d, "edit", tid, "--blocked-by", blocker.upper()) == 0
    assert Board(d).find_task(tid).blocked_by == blocker
    assert akc(d, "edit", tid, "--blocked-by", tid) == 1
    assert "can't block itself" in capsys.readouterr().err
    # en vim: el campo blocked_by está en la cabecera y se valida igual
    _fake_editor(tmp_path, monkeypatch, f"""
        import sys, re
        p = sys.argv[-1]
        s = open(p).read()
        s = re.sub(r"blocked_by:.*", "blocked_by: {N['b0000003']}" if "# ERROR" not in s
                   else "blocked_by: ''", s)
        open(p, "w").write(s)
    """)
    assert akc(d, "edit", tid) == 0  # 1ª vez otro objetivo → error; 2ª vez se quita
    assert "belongs to" in capsys.readouterr().err
    assert Board(d).find_task(tid).blocked_by == ""


def test_no_default_objective(tmp_path, capsys):
    d = tmp_path / "vacio"
    assert akc(d, "objective") == 0
    assert capsys.readouterr().out == "(no objectives)\n"
    assert not (d / "objectives.json").exists()
    assert akc(d, "new", "-y", "--title", "X", "-c", "ok") == 1
    assert "there are no objectives" in capsys.readouterr().err
    assert akc(d, "objective", "add", "Web", "La web") == 0
    assert [o["name"] for o in json.loads((d / "objectives.json").read_text())] == ["Web"]
