from __future__ import annotations

from datetime import date

from .models import ServiceClass, Status, Task

GLOBAL_WIP_LIMIT = 1


def global_doing_count(
    tasks: list[Task],
    excluding_id: str | None = None,
    visible_names: "set[str] | list[str] | None" = None,
) -> int:
    """Tareas en progreso fuera de Urgencias (el WIP global del tablero).

    `visible_names`, cuando se pasa, restringe el conteo a objetivos que
    siguen como carril en el tablero (activos + apagados). Sin él se
    contarían también tareas "en progreso" que quedaron huérfanas bajo un
    objetivo ya cerrado/archivado — invisibles en el tablero pero que
    seguirían bloqueando el WIP para siempre.
    """
    names = set(visible_names) if visible_names is not None else None
    return sum(
        1
        for t in tasks
        if t.service_class != ServiceClass.EXPEDITE
        and t.status == Status.DOING
        and t.id != excluding_id
        and (names is None or t.objective in names)
    )


def intangible_debt(tasks: list[Task]) -> int:
    """Cuántas tareas Intangibles "se deben" en total, a ojo de 1 por cada
    tarea Estándar/Fecha fija/Expedito ya terminada, descontando las
    Intangibles que ya se hicieron.

    Puramente informativo: no bloquea nada, solo indica una deuda
    acumulada a partir de todo lo que ya está en Hecho.
    """
    done = [t for t in tasks if t.status == Status.DONE]
    non_intangible_done = sum(1 for t in done if t.service_class != ServiceClass.INTANGIBLE)
    intangible_done = sum(1 for t in done if t.service_class == ServiceClass.INTANGIBLE)
    return max(0, non_intangible_done - intangible_done)


ROT_BASE_DAYS = 4
ROT_DAYS_PER_PRIORITY = 2
# Cuántos tramos tiene el medidor; también es la resolución con la que se
# considera que dos objetivos están "igual de podridos" al ordenar.
ROT_STEPS = 8


def lane_cadence_days(priority: int) -> int:
    """Días sin terminar ninguna tarea hasta que un objetivo está podrido del
    todo, según su prioridad (0 = máxima .. 5 = mínima): P0 = 4, P1 = 6,
    P2 = 8 ... P5 = 14. Cuanto más prioritario, antes se pudre."""
    return ROT_BASE_DAYS + ROT_DAYS_PER_PRIORITY * max(0, min(5, priority))


# Cuánto crece cada día la velocidad de pudrición respecto al día anterior,
# según la prioridad: un P0 abandonado se acelera mucho, un P5 poco.
ROT_ACCELERATION = {0: 0.30, 1: 0.25, 2: 0.20, 3: 0.15, 4: 0.10, 5: 0.05}


def rot_acceleration(priority: int) -> float:
    return ROT_ACCELERATION[max(0, min(5, priority))]


def last_done_by_objective(tasks: list[Task]) -> dict[str, date]:
    """Fecha de la última tarea terminada de cada objetivo. Pasarle también
    las archivadas: archivar una tarea hecha no debe pudrir su objetivo."""
    last: dict[str, date] = {}
    for t in tasks:
        if t.status == Status.DONE and t.completed_at:
            if t.completed_at > last.get(t.objective, date.min):
                last[t.objective] = t.completed_at
    return last


def objective_rot(
    priority: int,
    last_done: date | None,
    created_at: date | None = None,
    today: date | None = None,
) -> float:
    """Podredumbre del objetivo: 0.0 = se acaba de terminar algo, 1.0 = ha
    pasado su plazo entero (`lane_cadence_days`) sin terminar nada. Sigue
    creciendo por encima de 1.0 (para ordenar: lo más podrido va antes).

    La pudrición se acelera: lo que se pudre cada día es un
    `rot_acceleration(priority)` más que el día anterior. Sumando esa
    progresión geométrica y normalizando para que al cumplir el plazo valga
    exactamente 1.0:

        rot(d) = ((1 + a)^d - 1) / ((1 + a)^plazo - 1)

    Sin ninguna tarea terminada se cuenta desde la creación del objetivo."""
    today = today or date.today()
    reference = last_done or created_at
    if reference is None:
        return 1.0
    days_since = max(0, (today - reference).days)
    growth = 1.0 + rot_acceleration(priority)
    return (growth**days_since - 1.0) / (growth ** lane_cadence_days(priority) - 1.0)


def rot_level(rot: float) -> int:
    """Podredumbre en tramos enteros (sin tope), para comparar objetivos."""
    return int(rot * ROT_STEPS)


# A partir de aquí la podredumbre se considera "muy podrido".
ROT_VERY_ROTTEN = 2.0


def rot_meter(rot: float) -> str:
    """Medidor sin colores (se lee en blanco y negro), en dos fases:

    - 0 → 1 (fresco → podrido): los bloques llenos `█` se van vaciando `░`.
    - 1 → 2 (podrido → muy podrido): los huecos se van llenando de `╳`;
      a partir de 2 la barra entera es `╳`."""
    level = rot_level(rot)
    if level < ROT_STEPS:
        filled = ROT_STEPS - level
        return f"▕{'█' * filled}{'░' * (ROT_STEPS - filled)}▏"
    if rot >= ROT_VERY_ROTTEN:
        crossed = ROT_STEPS
    else:
        # Entre 1 y 2: de 1 a ROT_STEPS-1 cruces, nunca la barra entera.
        crossed = 1 + (level - ROT_STEPS) * (ROT_STEPS - 1) // ROT_STEPS
    return f"▕{'╳' * crossed}{'░' * (ROT_STEPS - crossed)}▏"


def rot_label(rot: float) -> str:
    if rot < 0.5:
        return "fresco"
    if rot < 1.0:
        return "pasándose"
    if rot < ROT_VERY_ROTTEN:
        return "podrido"
    return "muy podrido"
