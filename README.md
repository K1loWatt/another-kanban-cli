# akc — another kanban cli

CLI de kanban por objetivos. Usa los mismos archivos que Kanban TUI. Texto plano.
**Sin dependencias**: se distribuye como un único binario.

## Instalación

```
curl -fsSL https://raw.githubusercontent.com/K1loWatt/another-kanban-cli/main/scripts/install.sh | sh
```

```
~/.local/bin/akc       el binario (lo único que se reemplaza al actualizar)
~/.akc/config.json     ajustes (tasks_dir)
~/.akc/tasks/          tus tareas, por defecto
~/.akc/akc.log         el log
```

Para actualizar, vuelve a ejecutar el mismo comando: solo cambia el binario y
nunca toca las tareas ni la configuración. `AKC_BIN_DIR` cambia `~/.local/bin`
y `AKC_HOME` cambia `~/.akc`. Si tenías una versión anterior (binario en
`~/.akc/bin` y enlace en `~/.local/bin`), el instalador la sustituye.

Toda la CLI está en inglés (ayuda, preguntas, listados y errores); el
contenido de las tareas es el que tú escribas. Ayuda: `akc -h`,
`akc <command> -h`, `akc help <command>` (p. ej. `akc help objective`).

## Flujo

```
backlog --akc <id> refined--> refined --akc <id> doing--> doing --akc <id> done--> done
```

Para listar, una orden por columna:

```
akc backlog           el backlog, en orden
akc refined           las refinadas, listas para hacer, en orden (alias: akc refine)
akc doing             las que están en curso
akc done              las terminadas, la más reciente primero
```

Para mover, el id (o varios) y la columna de destino:

```
akc a12 a15 refined   pasa la a12 y la a15 del backlog a refined
akc a15 doing         empieza la a15 (de refined), si no está bloqueada
akc a15 a16 done      termina la a15 y la a16 (de doing)
akc a12 backlog       devuelve la a12 de refined al backlog
```

Basta con la letra de la columna: `akc a12 r` (refined), `akc a15 d` (doing),
`akc a15 o` (done), `akc a12 b` (backlog).
Solo se mueven tareas de la columna anterior; si alguna no está ahí, no se mueve
ninguna. Para mover una tarea a cualquier columna está `akc mv <id> <estado>`.

Los listados son tablas con cabecera: `ID  TASK  OBJECTIVE  ROT` (ROT es la
podredumbre del objetivo, `fresh` → `going off` → `rotten` → `very rotten`:
cuánto lleva sin terminar nada: 100% = su plazo entero, que va de
4 días en P0 a 14 en P5; puede pasar de 100%).

Todos los listados (tareas, objetivos y repetitivas) van de 20 en 20 y
terminan siempre con una línea que dice en qué página estás, cuántas hay y si
quedan más: `page 1/3 · 45 tasks · 2 more pages, next: --page 2` (o
`· last page`). Usa `--page N` y `--per-page N` para moverte,
y `-o <objetivo>` para ver solo las de un objetivo (`akc backlog -o Web`,
`akc ls -o Web`).

Cada tarea tiene un id de una letra y hasta 3 cifras: a1…a999, b1…b999, …
z999 (26 × 999 = 25 974 ids). Es lo que sale a la izquierda en los listados;
las mayúsculas dan igual. Las tareas con id numérico de versiones anteriores
conservan su número (12 → a12) y las que cree la TUI reciben el siguiente
libre; los `blocked_by` se actualizan.

Orden de los listados (el mismo que en los paneles de la TUI): primero las
que tienen fecha límite; luego el objetivo más abandonado y, si empatan, el
más prioritario; luego la fecha más cercana; luego la prioridad de la tarea.

## Tareas

```
akc new  (o akc add)             pregunta los campos y abre vim para el resto
akc edit ID                     abre el .md en vim
akc show ID                     imprime el .md
akc ls [-o OBJ] [-s ESTADO] [-a]   id  tarea  estado  objetivo  podredumbre
akc mv ID ESTADO                backlog | refined | doing | done
akc archive ID... / akc unarchive ID...
```

Los campos se pueden dar con flags, en `akc new` y en `akc edit`:
`--title`, `-o/--objective`, `--type`, `-p/--priority`, `--due DD/MM/AAAA`,
`--labels a,b`, `-s/--status`, `--blocked-by ID`, `-d/--description` y
`-c/--criteria`. Con `""` se vacía un campo (`--due ""`, `--blocked-by ""`).

`--blocked-by` (y la pregunta "Blocked by" de `akc new`, y el campo
`blocked_by` en vim) acepta el id de otra tarea del mismo objetivo. Mientras esa
tarea no esté terminada, la bloqueada no sale en los listados y no puede pasar
a doing.

```
akc edit a12 -p 1 --due 24/12/2026       cambia solo esos campos, sin vim
akc edit a12 --blocked-by a7             bloqueada por la a7 (mismo objetivo)
akc new --title "Revisar logs" -o Web    pregunta solo lo que falta
akc new -y --title "Pagar luz" --type fixed_date --due 24/12/2026 -c "Recibo pagado"
```

`akc new` sin flags pregunta el título, el objetivo, el tipo, la prioridad, la fecha
(dd/mm/yyyy), las etiquetas, por qué tarea está bloqueada y el estado. En las
preguntas con opciones basta con lo que va entre paréntesis: `Type (s)tandard,
(f)ixed_date, (e)xpedite, (i)ntangible [standard]` acepta `f`. Cada opción tiene
su propia letra: si dos empiezan igual, la segunda usa otra letra de su nombre
(`(S)alud, S(i)stema`: `s` es Salud, `i` es Sistema; `(d)oing, d(o)ne`). El
valor por defecto va entre corchetes. Las letras valen también en `--type`,
`-s` y `akc mv` (`akc mv a12 r`). Después abre vim para escribir la
descripción, el criterio de aceptación y el resto de campos.

Al guardar en vim se valida la tarea. Si algo falla, vim se reabre con
`# ERROR:` en la primera línea. Para cancelar, sal con `:cq`. Para usar otro
editor, define `AKC_EDITOR`.

Tipos: `standard`; `fixed_date` (necesita fecha); `expedite` (urgente);
`intangible` (importante pero no urgente). No hay límites de WIP ni de
objetivos activos: lo único que impide empezar una tarea es que esté
bloqueada (`blocked_by` una tarea sin terminar).

## Objetivos (`akc objective` o `akc obj`)

```
akc objective                                   ID  OBJECTIVE  PRIORITY  STATE  ROT
akc objective add NOMBRE "descripción" [-p 0-5] [-r "por qué"]
akc objective tasks OBJ [-s ESTADO] [-a] [--page N]   sus tareas, paginadas
akc objective pause | resume | close | reopen | delete OBJ
akc objective priority OBJ 0-5
```

Los objetivos también tienen id numérico (1, 2, 3…). Donde se pide un objetivo
(`OBJ`, `-o`) vale el id o el nombre: `akc obj tasks 2`, `akc refined -o Web`.

## Repetitivas

```
akc repetitive                         ID  NAME  DUE  EVERY
akc repetitive add "Limpiar baño" 14
akc repetitive done ID... [--date DD/MM/AAAA]
akc repetitive rm ID...
```

## Métricas y ajustes

```
akc metrics [-d DÍAS] [-W ANCHO] [-H ALTO] [-o OBJ]
akc settings                                  muestra tasks_dir y dónde está el log
akc settings set tasks_dir ~/MEGA/KanbanTasks
```

El único ajuste es `tasks_dir`. El `settings.json` de la TUI se ignora.

Carpeta de tareas, por prioridad: `--tasks-dir`, `AKC_TASKS_DIR`, `tasks_dir`
en `~/.akc/config.json`, y si no, `~/.akc/tasks` (una carpeta nueva). Para usar
el tablero de la TUI: `akc settings set tasks_dir ~/.local/bin/KanbanTasks`.

## Errores y log

Todo queda apuntado en `~/.akc/akc.log`: cada orden, cada cambio de columna y
cada error con su traza. El log rota solo a los 512 KB.

- Si una tarea no se puede leer (archivo roto), se ignora y se avisa. El resto
  del tablero funciona igual y el archivo no se toca.
- Si `objectives.json` o `recurring.json` están rotos, akc para con un error y
  no los sobrescribe.
- Los errores (no se puede mover una tarea, está bloqueada, id que no existe,
  fallo inesperado…) salen en rojo por stderr. Si se redirige la salida o
  existe `NO_COLOR`, salen sin color.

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
git tag v3.4.0 && git push origin v3.4.0
```

El workflow `.github/workflows/release.yml` comprueba que el tag está en `main`
y coincide con `__version__`, pasa los tests, compila con `build.sh` y crea la
release de GitHub con el binario `akc-linux-x86_64`.
