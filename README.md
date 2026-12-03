# kb

CLI de kanban por objetivos. Usa los mismos archivos que Kanban TUI. Texto plano.
**Sin dependencias**: solo Python 3.10+.

La ayuda está en inglés: `kb -h`, `kb <command> -h`, `kb help <command>`
(p. ej. `kb help objective`, `kb help repetitive`).

## Flujo

```
backlog --refine--> refined --batch--> doing --work/done--> done

kb refine            lista las pendientes en orden
kb refine 12 15      pasa la 12 y la 15 a refined
kb batch             lista las refinadas en orden
kb batch 15          pasa la 15 a doing (si el WIP lo permite)
kb work              lista las que están en curso
kb work 15           la marca como done (igual que kb done 15)
```

Los listados son tablas con cabecera: `ID  TAREA  OBJETIVO  PODREDUMBRE`
(cuánto lleva el objetivo sin terminar nada: 100% = su plazo entero, que va de
4 días en P0 a 14 en P5; puede pasar de 100%). Hay 20 tareas por página; usa `--page 2` y `--per-page N` para ver más,
y `-o <objetivo>` para ver solo las de un objetivo (`kb refine -o Web`,
`kb ls -o Web`).

Cada tarea tiene un id numérico (1, 2, 3…), el número que sale a la izquierda
en los listados. Las tareas antiguas, y las que cree la TUI, reciben su
número automáticamente; los `blocked_by` se actualizan.

Orden de los listados (el mismo que en los paneles de la TUI): primero las
que tienen fecha límite; luego el objetivo más abandonado y, si empatan, el
más prioritario; luego la fecha más cercana; luego la prioridad de la tarea.

## Tareas

```
kb new  (o kb add)             pregunta los campos y abre vim para el resto
kb edit ID                     abre el .md en vim
kb show ID                     imprime el .md
kb ls [-o OBJ] [-s ESTADO] [-a]   id  estado  objetivo  título
kb mv ID ESTADO                backlog | refined | doing | done
kb done ID...
kb archive ID... / kb unarchive ID...
```

Los campos se pueden dar con flags, en `kb new` y en `kb edit`:
`--title`, `-o/--objective`, `--type`, `-p/--priority`, `--due DD/MM/AAAA`,
`--labels a,b`, `-s/--status`, `--blocked-by ID`, `-d/--description` y
`-c/--criteria`. Con `""` se vacía un campo (`--due ""`).

```
kb edit 12 -p 1 --due 24/12/2026        cambia solo esos campos, sin vim
kb new --title "Revisar logs" -o Web    pregunta solo lo que falta
kb new -y --title "Pagar luz" --type fixed_date --due 24/12/2026 -c "Recibo pagado"
```

`kb new` sin flags pregunta el título, el objetivo, el tipo, la prioridad, la fecha
(DD/MM/AAAA), las etiquetas y el estado. Muestra las opciones entre paréntesis
y el valor por defecto entre corchetes. Después abre vim para escribir la
descripción, el criterio de aceptación y el resto de campos.

Al guardar en vim se valida la tarea. Si algo falla, vim se reabre con
`# ERROR:` en la primera línea. Para cancelar, sal con `:cq`. Para usar otro
editor, define `KANBAN_EDITOR`.

Tipos: `standard`; `fixed_date` (necesita fecha); `expedite` (urgente, con su
propio límite de WIP); `intangible`.

## Objetivos (`kb objective` o `kb obj`)

```
kb objective                                   nombre  prioridad  estado
kb objective add NOMBRE "descripción" [-p 0-5] [-r "por qué"]
kb objective pause | resume | close | reopen | delete NOMBRE
kb objective priority NOMBRE 0-5
```

## Repetitivas

```
kb repetitive                         id  próximo vencimiento  intervalo  nombre
kb repetitive add "Limpiar baño" 14
kb repetitive done ID... [--date DD/MM/AAAA]
kb repetitive rm ID...
```

## Métricas y ajustes

```
kb metrics [-d DÍAS] [-W ANCHO] [-H ALTO] [-o OBJ]
kb settings
kb settings set global_wip_limit 2
kb settings set tasks_dir ~/MEGA/KanbanTasks
```

Carpeta de tareas, por prioridad: `--tasks-dir`, `KANBAN_TASKS_DIR`,
`KANBAN_TUI_TASKS_DIR`, `~/.config/kanban-cli/config.json`,
`~/.config/kanban-tui/config.json`, `~/.local/bin/KanbanTasks`,
`~/.local/share/kanban-cli/KanbanTasks`.

## Desarrollo

```
./dev [orden]        ejecuta sobre un tablero de prueba en /tmp/kb-demo
./dev --reset ...    recrea el tablero de prueba
./dev test           ejecuta los tests (usan pytest y PyYAML)
```

## Binario y releases

```
./build.sh           crea dist/kb-<os>-<arch> con PyInstaller (no necesita Python para ejecutarse)
```

Para publicar una versión: sube `__version__` en `src/kanban_cli/__init__.py` (y
`version` en `pyproject.toml`), haz commit en `main` y crea el tag:

```
git tag v3.2.0 && git push origin v3.2.0
```

El workflow `.github/workflows/release.yml` comprueba que el tag está en `main`
y coincide con `__version__`, pasa los tests, compila con `build.sh` y crea la
release de GitHub con el binario `kb-linux-x86_64`.
