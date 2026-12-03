"""Diagrama de Flujo Acumulado (CFD) en texto para la terminal.

Para cada día cuenta cuántas tareas habían llegado *al menos* a cada etapa
(Pendientes → Refinadas → En progreso → Hecho) y las apila: Hecho abajo,
Pendientes arriba. El grosor vertical de cada banda es el trabajo que hay en
esa columna ese día; la distancia horizontal entre bandas, el tiempo que
tarda el trabajo en atravesarlas.

Fechas que se usan de cada tarea: `created_at` (llega a Pendientes),
`refined_at`, `started_at` y `completed_at`. Si falta una etapa intermedia
(p. ej. tareas anteriores a `refined_at`), se toma la de la etapa siguiente:
quien ya empezó, ya pasó por refinada.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .models import Task

# Etapas de abajo arriba en el gráfico (orden inverso al del flujo). Cuatro
# texturas bien distintas (macizo, damero, rayado, punteado) en vez de
# sombreados del mismo tipo, para que se distingan en blanco y negro.
BANDS = [
    ("Hecho", "█"),
    ("En progreso", "▚"),
    ("Refinadas", "╱"),
    ("Pendientes", "·"),
]

Y_AXIS_WIDTH = 6  # "  12 ┤"


@dataclass
class DayCounts:
    day: date
    arrived: int  # han llegado a Pendientes (o más allá)
    refined: int  # han llegado a Refinadas (o más allá)
    started: int  # han llegado a En progreso (o más allá)
    done: int  # están en Hecho

    def stacked(self) -> list[int]:
        """Altura acumulada de cada banda, de abajo arriba (igual que BANDS)."""
        return [self.done, self.started, self.refined, self.arrived]


def _as_date(value: date | datetime) -> date:
    return value.date() if isinstance(value, datetime) else value


def stage_dates(task: Task) -> tuple[date, date | None, date | None, date | None]:
    """Cuándo llegó la tarea a cada etapa: (pendientes, refinada, en curso,
    hecho). Una etapa sin fecha hereda la de la siguiente alcanzada, y
    ninguna es anterior a la creación."""
    arrived = _as_date(task.created_at)
    done = task.completed_at
    started = task.started_at or done
    refined = task.refined_at or started

    def clamp(value: date | None) -> date | None:
        return max(value, arrived) if value is not None else None

    return arrived, clamp(refined), clamp(started), clamp(done)


def cumulative_flow(tasks: list[Task], start: date, end: date) -> list[DayCounts]:
    stages = [stage_dates(t) for t in tasks]
    series: list[DayCounts] = []
    day = start
    while day <= end:
        counts = [sum(1 for s in stages if s[i] is not None and s[i] <= day) for i in range(4)]
        series.append(DayCounts(day, *counts))
        day += timedelta(days=1)
    return series


def first_day(tasks: list[Task]) -> date | None:
    if not tasks:
        return None
    return min(_as_date(t.created_at) for t in tasks)


def render_cfd(series: list[DayCounts], width: int, height: int) -> list[str]:
    """Dibuja el CFD en `width` x `height` caracteres (ejes incluidos) y
    devuelve las líneas, sin markup. `series` debe caber: como mucho un día
    por columna del área de dibujo."""
    plot_width = max(1, width - Y_AXIS_WIDTH)
    plot_height = max(3, height - 2)  # 2 filas: eje X y fechas
    days = len(series)
    if days == 0:
        return []
    per_day = max(1, plot_width // days)
    used_width = per_day * days
    top = max(1, max(d.arrived for d in series))

    lines: list[str] = []
    label_rows = {0: top, plot_height // 2: round(top / 2), plot_height - 1: 0}
    for row in range(plot_height):
        # Valor que representa el centro de esta fila de celdas.
        level = (plot_height - row - 0.5) * top / plot_height
        cells = []
        for counts in series:
            char = " "
            for (_, glyph), height_value in zip(BANDS, counts.stacked()):
                if level < height_value:
                    char = glyph
                    break
            cells.append(char * per_day)
        if row in label_rows:
            axis = f"{label_rows[row]:>4} ┤"
        else:
            axis = "     │"
        lines.append(axis + "".join(cells))

    lines.append("     └" + "─" * used_width)
    lines.append(" " * Y_AXIS_WIDTH + _date_labels(series, per_day, used_width))
    return lines


def _date_labels(series: list[DayCounts], per_day: int, used_width: int) -> str:
    """Fechas dd/mm bajo el eje X: primera, última y las que quepan entre medias."""
    label_len = 5
    row = [" "] * used_width
    gap = label_len + 3
    positions = list(range(0, used_width - label_len + 1, max(gap, per_day)))
    last = used_width - label_len
    if positions and last - positions[-1] < gap:
        positions[-1] = last
    elif not positions or positions[-1] != last:
        positions.append(max(0, last))
    for pos in positions:
        day = series[min(len(series) - 1, pos // per_day)].day
        label = day.strftime("%d/%m")
        for i, ch in enumerate(label):
            if 0 <= pos + i < used_width:
                row[pos + i] = ch
    return "".join(row)


def legend(today: DayCounts) -> str:
    """Leyenda con cuántas tareas hay *ahora* en cada columna."""
    in_column = {
        "Pendientes": today.arrived - today.refined,
        "Refinadas": today.refined - today.started,
        "En progreso": today.started - today.done,
        "Hecho": today.done,
    }
    return "    ".join(f"{glyph} {name} {in_column[name]}" for name, glyph in reversed(BANDS))
