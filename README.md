# akc — another kanban cli

CLI de kanban por objetivos. Usa los mismos archivos que Kanban TUI. Texto plano.
**Sin dependencias**: se distribuye como un único binario.

## Instalación

```
curl -fsSL https://raw.githubusercontent.com/K1loWatt/another-kanban-cli/main/scripts/install.sh | sh
```

Se instala todo en `~/.akc`:

```
~/.akc/bin/akc         el binario (lo que se reemplaza al actualizar)
~/.akc/config.json     ajustes (tasks_dir)
~/.akc/tasks/          tus tareas, por defecto
~/.local/bin/akc       enlace al binario, para tenerlo en el PATH
```

Para actualizar, vuelve a ejecutar el mismo comando: solo cambia el binario y
nunca toca las tareas ni la configuración. `AKC_HOME` cambia `~/.akc` por otra
carpeta.

La ayuda está en inglés: `akc -h`, `akc <command> -h`, `akc help <command>`
(p. ej. `akc help objective`, `akc help repetitive`).

## Flujo

```
backlog --refine--> refined --batch--> doing --work/done--> done

akc refine            lista las pendientes en orden
akc refine 12 15      pasa la 12 y la 15 a refined
akc batch             lista las refinadas en orden
akc batch 15          pasa la 15 a doing (si el WIP lo permite)
akc work              lista las que están en curso
akc work 15           la marca como done (igual que akc done 15)
```

Los listados son tablas con cabecera: `ID  TAREA  OBJETIVO  PODREDUMBRE`
(cuánto lleva el objetivo sin terminar nada: 100% = su plazo entero, que va de
4 días en P0 a 14 en P5; puede pasar de 100%). Hay 20 tareas por página; usa `--page 2` y `--per-page N` para ver más,
y `-o <objetivo>` para ver solo las de un objetivo (`akc refine -o Web`,
`akc ls -o Web`).

Cada tarea tiene un id numérico (1, 2, 3…), el número que sale a la izquierda
en los listados. Las tareas antiguas, y las que cree la TUI, reciben su
número automáticamente; los `blocked_by` se actualizan.

Orden de los listados (el mismo que en los paneles de la TUI): primero las
que tienen fecha límite; luego el objetivo más abandonado y, si empatan, el
más prioritario; luego la fecha más cercana; luego la prioridad de la tarea.

## Tareas

```
akc new  (o akc add)             pregunta los campos y abre vim para el resto
akc edit ID                     abre el .md en vim
akc show ID                     imprime el .md
akc ls [-o OBJ] [-s ESTADO] [-a]   id  estado  objetivo  título
akc mv ID ESTADO                backlog | refined | doing | done
akc done ID...
akc archive ID... / akc unarchive ID...
```

Los campos se pueden dar con flags, en `akc new` y en `akc edit`:
`--title`, `-o/--objective`, `--type`, `-p/--priority`, `--due DD/MM/AAAA`,
`--labels a,b`, `-s/--status`, `--blocked-by ID`, `-d/--description` y
`-c/--criteria`. Con `""` se vacía un campo (`--due ""`).

```
akc edit 12 -p 1 --due 24/12/2026        cambia solo esos campos, sin vim
akc new --title "Revisar logs" -o Web    pregunta solo lo que falta
akc new -y --title "Pagar luz" --type fixed_date --due 24/12/2026 -c "Recibo pagado"
```

`akc new` sin flags pregunta el título, el objetivo, el tipo, la prioridad, la fecha
(DD/MM/AAAA), las etiquetas y el estado. Muestra las opciones entre paréntesis
y el valor por defecto entre corchetes. Después abre vim para escribir la
descripción, el criterio de aceptación y el resto de campos.

Al guardar en vim se valida la tarea. Si algo falla, vim se reabre con
`# ERROR:` en la primera línea. Para cancelar, sal con `:cq`. Para usar otro
editor, define `AKC_EDITOR`.

Tipos: `standard`; `fixed_date` (necesita fecha); `expedite` (urgente, con su
propio límite de WIP); `intangible`.

## Objetivos (`akc objective` o `akc obj`)

```
akc objective                                   nombre  prioridad  estado
akc objective add NOMBRE "descripción" [-p 0-5] [-r "por qué"]
akc objective pause | resume | close | reopen | delete NOMBRE
akc objective priority NOMBRE 0-5
```

## Repetitivas

```
akc repetitive                         id  próximo vencimiento  intervalo  nombre
akc repetitive add "Limpiar baño" 14
akc repetitive done ID... [--date DD/MM/AAAA]
akc repetitive rm ID...
```

## Métricas y ajustes

```
akc metrics [-d DÍAS] [-W ANCHO] [-H ALTO] [-o OBJ]
akc settings
akc settings set global_wip_limit 2
akc settings set tasks_dir ~/MEGA/KanbanTasks
```

Carpeta de tareas, por prioridad: `--tasks-dir`, `AKC_TASKS_DIR`,
`KANBAN_TUI_TASKS_DIR`, `~/.akc/config.json`, `~/.config/kanban-tui/config.json`,
`~/.local/bin/KanbanTasks` (la de la TUI, si existe), `~/.akc/tasks`.

## Desarrollo

```
./dev [orden]        ejecuta sobre un tablero de prueba en /tmp/akc-demo
./dev --reset ...    recrea el tablero de prueba
./dev test           ejecuta los tests (usan pytest y PyYAML)
```

## Binario y releases

```
./build.sh                                   crea dist/akc-<os>-<arch> con PyInstaller
./scripts/install.sh dist/akc-linux-x86_64   lo instala en ~/.akc
```

Para publicar una versión: sube `__version__` en `src/akc/__init__.py` (y
`version` en `pyproject.toml`), haz commit en `main` y crea el tag:

```
git tag v3.2.0 && git push origin v3.2.0
```

El workflow `.github/workflows/release.yml` comprueba que el tag está en `main`
y coincide con `__version__`, pasa los tests, compila con `build.sh` y crea la
release de GitHub con el binario `akc-linux-x86_64`.
