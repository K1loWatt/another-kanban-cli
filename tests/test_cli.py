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
from akc.board import Board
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
    for cmd, expected in (("refine", REFINE), ("batch", BATCH), ("work", WORK)):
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
    assert out.splitlines()[0].split() == ["OBJETIVO", "PRIORIDAD", "ESTADO", "PODREDUMBRE"]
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


def test_migration_gives_numeric_ids_and_updates_blocked_by(tmp_path):
    d = write_board(tmp_path / "t", numeric=False)
    b = Board(d)
    ids = [t.id for t in b.all_tasks]
    assert all(i.isdigit() for i in ids) and len(set(ids)) == len(ids)
    blocked = next(t for t in b.tasks if t.title == "libro bloqueada")
    blocker = next(t for t in b.tasks if t.title == "libro refinada")
    assert blocked.blocked_by == blocker.id
    assert Board(d).renumbered == 0  # solo la primera vez


def test_new_tui_task_gets_next_number(d):
    (d / "x.md").write_text("---\nid: abcdef12\ntitle: de la TUI\nobjective: Web\n---\n\nx\n")
    b = Board(d)
    assert b.renumbered == 1
    assert b.find_task(str(len(N) + 1)).title == "de la TUI"


def test_numeric_ids_are_exact(d, capsys):
    assert akc(d, "done", "99") == 1  # no hay 99; nunca se toma la 9 o la 99x


# ── flujo ────────────────────────────────────────────────────────────────


def test_refine_by_id(d):
    assert akc(d, "refine", REFINE[2], REFINE[0]) == 0
    b = Board(d)
    for tid in (REFINE[0], REFINE[2]):
        assert b.find_task(tid).status == Status.REFINED
        assert b.find_task(tid).refined_at == date.today()


def test_refine_rejects_task_not_in_listing(d, capsys):
    assert akc(d, "refine", N["r0000001"]) == 1
    assert "no está en este listado" in capsys.readouterr().err


def test_batch_respects_wip_in_panel_order(tmp_path, capsys):
    d = write_board(tmp_path / "t", global_wip=4)  # 3 en curso: cabe 1 no-expedito
    assert akc(d, "batch", N["r0000001"], N["r0000002"], N["r0000004"]) == 0
    b = Board(d)
    assert b.find_task(N["r0000002"]).status == Status.DOING  # va antes en el orden
    assert b.find_task(N["r0000001"]).status == Status.REFINED  # ya no hay hueco
    assert b.find_task(N["r0000004"]).status == Status.DOING  # expedito: su propio límite
    assert "no entra" in capsys.readouterr().err


def test_work_and_done(d):
    assert akc(d, "work", WORK[0]) == 0
    assert akc(d, "done", N["b0000001"]) == 0
    b = Board(d)
    assert b.find_task(WORK[0]).status == Status.DONE
    assert b.find_task(N["b0000001"]).completed_at == date.today()


def test_mv_blocked_refused(d, capsys):
    assert akc(d, "mv", N["b0000008"], "doing") == 1
    assert "Bloqueada" in capsys.readouterr().err


# ── objetivos y repetitivas ──────────────────────────────────────────────


def test_objective_commands(d, capsys):
    # el fixture ya tiene 5 activos y el tope por defecto es 4
    assert akc(d, "objective", "add", "Nuevo", "Una descripción", "-p", "1") == 1
    assert "objetivos activos" in capsys.readouterr().err
    assert akc(d, "settings", "set", "max_active_objectives", "6") == 0
    assert akc(d, "objective", "add", "Nuevo", "Una descripción", "-p", "1") == 0
    capsys.readouterr()
    assert akc(d, "objective", "pause", "Web") == 0
    assert akc(d, "objective", "priority", "infra", "0") == 0
    akc(d, "objective")
    out = capsys.readouterr().out
    rows = {l.split()[0]: l.split()[1:4] for l in out.splitlines()[3:]}  # tras la cabecera
    assert rows["Web"] == ["P0", "apagado", "-"]
    assert rows["Infra"][:2] == ["P0", "activo"] and rows["Infra"][2].endswith("%")
    assert rows["Nuevo"][:2] == ["P1", "activo"]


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
    t = Board(d).find_task(str(len(N) + 1))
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
    assert Board(d).find_task(str(len(N) + 1)).due_date is None


def test_new_cancelled_in_vim(d, tmp_path, monkeypatch):
    _fake_editor(tmp_path, monkeypatch, "import sys; sys.exit(1)\n")  # como :cq
    monkeypatch.setattr(sys, "stdin", io.StringIO("T\n\n\n\n\n\n\n"))
    before = len(list(d.glob("*.md")))
    assert akc(d, "new") == 0
    assert len(list(d.glob("*.md"))) == before


def test_edit_invalid_reopens_then_fixes(d, tmp_path, monkeypatch):
    # 1ª vez: pasa a doing con el WIP lleno → error; 2ª vez: se queda en refined.
    _fake_editor(tmp_path, monkeypatch, """
        import sys
        p = sys.argv[1]
        s = open(p).read()
        if '# ERROR' in s:
            s = s.replace('status: doing', 'status: refined').replace('title: infra refinada', 'title: cambiada')
        else:
            s = s.replace('status: refined', 'status: doing')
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
    assert akc(d, "edit", N["r0000001"], "-s", "doing") == 1  # WIP lleno
    assert "WIP" in capsys.readouterr().err
    assert Board(d).find_task(N["r0000001"]).status == Status.REFINED
    assert akc(d, "edit", N["b0000001"], "--blocked-by", N["r0000003"]) == 1  # otro objetivo
    with pytest.raises(SystemExit):
        akc(d, "edit", N["b0000001"], "-p", "9")
    assert "invalid priority" in capsys.readouterr().err


def test_new_with_flags(d, monkeypatch, capsys):
    monkeypatch.setenv("AKC_EDITOR", "false")
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))  # no debe preguntar nada
    assert akc(d, "new", "-y", "--title", "Pagar luz", "--type", "fixed_date",
              "--due", "24/12/2027", "-o", "salud", "-c", "Recibo pagado") == 0
    t = Board(d).find_task(str(len(N) + 1))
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
    t = Board(d).find_task(str(len(N) + 1))
    assert (t.objective, t.service_class, t.acceptance_criteria) == ("Web", ServiceClass.INTANGIBLE, "Pasan en CI.")


def test_metrics_plain(d, capsys):
    assert akc(d, "metrics", "-W", "60", "-H", "8") == 0
    out = capsys.readouterr().out
    assert "█" in out and "\x1b[" not in out


def test_help_explains_ids(capsys):
    with pytest.raises(SystemExit):
        cli.main(["done", "-h"])
    out = capsys.readouterr().out
    assert out.startswith("usage: akc done [-h] <id> [<id> ...]")
    assert "the number on the left of every listing" in out


def test_help_command_and_group_helps(capsys):
    assert cli.main(["help", "objective"]) == 0
    out = capsys.readouterr().out
    assert "usage: akc objective [<subcommand>] [<args>]" in out
    assert "priority <name> <0-5>" in out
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
