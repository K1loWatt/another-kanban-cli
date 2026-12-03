"""Tablero de prueba que ejercita cada criterio del orden de los paneles:
fechas límite, objetivos con distinta podredumbre y prioridad, empates,
bloqueos, un objetivo apagado y tareas archivadas que cuentan para la
podredumbre. Sin dependencias de la CLI ni de la TUI (solo yaml + json)."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

TODAY = date.today()


def d(days: int) -> date:
    return TODAY + timedelta(days=days)


OBJECTIVES = [
    # id, name, priority, status, created days ago
    ("aaaa0001", "Web", 0, "active", 20),
    ("aaaa0002", "Infra", 3, "active", 30),
    ("aaaa0003", "Salud", 5, "active", 3),
    ("aaaa0004", "Apagado", 1, "paused", 10),
    ("aaaa0005", "Libro", 1, "active", 10),
    ("aaaa0006", "Gemelo", 3, "active", 30),  # misma podredumbre que Infra
]

# id, title, status, class, objective, priority, due, completed, archived, blocked_by, created
TASKS = [
    # completadas (fijan la podredumbre de cada objetivo)
    ("d0000001", "web hecha", "done", "standard", "Web", 3, None, d(-1), False, "", -15),
    ("d0000002", "infra hecha", "done", "standard", "Infra", 3, None, d(-9), False, "", -25),
    ("d0000003", "libro hecha archivada", "done", "standard", "Libro", 3, None, d(-5), True, "", -9),
    ("d0000004", "gemelo hecha", "done", "standard", "Gemelo", 3, None, d(-9), False, "", -25),
    ("d0000005", "salud archivada sin hacer", "backlog", "standard", "Salud", 3, None, None, True, "", -2),
    # pendientes
    ("b0000001", "web sin fecha p2", "backlog", "standard", "Web", 2, None, None, False, "", -10),
    ("b0000002", "web con fecha lejana", "backlog", "fixed_date", "Web", 3, d(40), None, False, "", -9),
    ("b0000003", "infra sin fecha p4", "backlog", "standard", "Infra", 4, None, None, False, "", -8),
    ("b0000004", "infra sin fecha p1", "backlog", "intangible", "Infra", 1, None, None, False, "", -7),
    ("b0000005", "infra con fecha", "backlog", "fixed_date", "Infra", 3, d(30), None, False, "", -6),
    ("b0000006", "salud sin fecha", "backlog", "standard", "Salud", 3, None, None, False, "", -2),
    ("b0000007", "apagado no sale", "backlog", "standard", "Apagado", 0, None, None, False, "", -5),
    ("b0000008", "libro bloqueada", "backlog", "standard", "Libro", 0, None, None, False, "r0000005", -5),
    ("b0000009", "libro bloqueo resuelto", "backlog", "standard", "Libro", 2, None, None, False, "d0000003", -5),
    ("b0000010", "gemelo empate a", "backlog", "standard", "Gemelo", 3, None, None, False, "", -4),
    ("b0000011", "gemelo empate b", "backlog", "standard", "Gemelo", 3, None, None, False, "", -3),
    ("b0000012", "libro con fecha cercana", "backlog", "expedite", "Libro", 3, d(20), None, False, "", -4),
    ("b0000013", "web misma fecha p1", "backlog", "standard", "Web", 1, d(40), None, False, "", -3),
    # refinadas
    ("r0000001", "infra refinada", "refined", "standard", "Infra", 3, None, None, False, "", -8),
    ("r0000002", "web refinada fecha", "refined", "fixed_date", "Web", 2, d(25), None, False, "", -8),
    ("r0000003", "salud refinada", "refined", "standard", "Salud", 0, None, None, False, "", -2),
    ("r0000004", "expedito refinada", "refined", "expedite", "Libro", 1, None, None, False, "", -6),
    ("r0000005", "libro refinada", "refined", "standard", "Libro", 2, None, None, False, "", -6),
    ("r0000006", "apagado refinada", "refined", "standard", "Apagado", 2, None, None, False, "", -6),
    ("r0000007", "gemelo refinada", "refined", "intangible", "Gemelo", 4, None, None, False, "", -6),
    # en progreso
    ("p0000001", "web en curso", "doing", "standard", "Web", 3, None, None, False, "", -10),
    ("p0000002", "apagado en curso", "doing", "standard", "Apagado", 3, None, None, False, "", -10),
    ("p0000003", "infra en curso fecha", "doing", "fixed_date", "Infra", 3, d(15), None, False, "", -10),
]


# Ids numéricos (los de la CLI) equivalentes a los ids de arriba.
NUMERIC_ID = {row[0]: str(i) for i, row in enumerate(TASKS, 1)}


def write_board(
    tasks_dir: Path, *, global_wip: int = 3, expedite_wip: int = 1, numeric: bool = True
) -> Path:
    """`numeric=False` deja los ids antiguos (hex), como los de la TUI."""
    ids = NUMERIC_ID if numeric else {k: k for k in NUMERIC_ID}
    tasks_dir.mkdir(parents=True, exist_ok=True)
    objectives = [
        {
            "id": oid,
            "name": name,
            "description": f"Descripción de {name}",
            "reason": "",
            "status": status,
            "priority": prio,
            "created_at": d(-ago).isoformat(),
            "closed_at": None,
        }
        for oid, name, prio, status, ago in OBJECTIVES
    ]
    (tasks_dir / "objectives.json").write_text(json.dumps(objectives, indent=2), encoding="utf-8")
    (tasks_dir / "settings.json").write_text(
        json.dumps({"global_wip_limit": global_wip, "expedite_doing_limit": expedite_wip}),
        encoding="utf-8",
    )
    for tid, title, status, klass, obj, prio, due, completed, archived, blocked, created in TASKS:
        created_at = datetime.combine(d(created), datetime.min.time()).replace(hour=9)
        meta = {
            "id": ids[tid],
            "title": title,
            "status": status,
            "service_class": klass,
            "objective": obj,
            "priority": prio,
            "labels": [],
            "due_date": due,
            "refined_at": None,
            "started_at": d(-1) if status in ("doing", "done") else None,
            "completed_at": completed,
            "blocked_by": ids.get(blocked, blocked),
            "planned": False,
            "archived": archived,
            "created_at": created_at,
            "updated_at": created_at,
        }
        front = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True)
        body = f"Descripción de {title}\n\n## Criterio de aceptación\n\nHecho cuando {title}.\n"
        (tasks_dir / f"{tid}.md").write_text(f"---\n{front}---\n\n{body}", encoding="utf-8")
    return tasks_dir
