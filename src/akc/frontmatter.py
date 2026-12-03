"""Lector/escritor mínimo de la cabecera YAML de las tareas, sin dependencias.

Solo cubre lo que usan los archivos de tareas (lo que escribe la TUI con
yaml.safe_dump y lo que se teclea en vim): `clave: valor` con texto, números,
true/false, null, fechas, fechas con hora y listas (`[a, b]` o líneas `- a`).
Lo que escribe se puede leer con PyYAML, así que la TUI sigue entendiéndolo.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime

_INT = re.compile(r"[-+]?(0|[1-9][0-9]*)")
_FLOAT = re.compile(r"[-+]?(\.[0-9]+|[0-9]+\.[0-9]*)([eE][-+]?[0-9]+)?|[-+]?\.(inf|Inf|INF)|\.(nan|NaN|NAN)")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_DATETIME = re.compile(r"\d{4}-\d{2}-\d{2}[ Tt]\d{1,2}:\d{2}:\d{2}(\.\d+)?")
# Lo que YAML 1.1 podría leer como número (octal 0123, 1_000, 0x1F, 1:30…).
_NUMBERISH = re.compile(r"[-+]?[0-9][0-9a-fA-FxXoO_:.]*")
_BOOLS = {"true": True, "false": False}
_YAML_WORDS = {"yes", "no", "on", "off", "y", "n", "true", "false", "null", "~"}
# Texto que se escribe sin comillas: solo letras, números y poco más.
_PLAIN_SAFE = re.compile(r"\w[\w .()/+-]*")


def _strip_comment(raw: str) -> str:
    """Quita un comentario ` # ...` fuera de comillas."""
    quote, escaped = None, False
    for i, ch in enumerate(raw):
        if quote:
            if escaped:
                escaped = False
            elif ch == "\\" and quote == '"':
                escaped = True
            elif ch == "'" and quote == "'" and raw[i + 1 : i + 2] == "'":
                escaped = True  # '' dentro de comillas simples es una '
            elif ch == quote:
                quote = None
        elif ch in "\"'" and (i == 0 or raw[i - 1] in " [,"):
            quote = ch
        elif ch == "#" and (i == 0 or raw[i - 1] in " \t"):
            return raw[:i].rstrip()
    return raw.strip()


def _split_flow(inner: str) -> list[str]:
    items, buf, quote, escaped = [], [], None, False
    for i, ch in enumerate(inner):
        if quote:
            buf.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\" and quote == '"':
                escaped = True
            elif ch == "'" and quote == "'" and inner[i + 1 : i + 2] == "'":
                escaped = True
            elif ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
            buf.append(ch)
        elif ch == ",":
            items.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if "".join(buf).strip():
        items.append("".join(buf).strip())
    return items


def scalar(raw: str):
    raw = raw.strip()
    if raw in ("", "~", "null", "Null", "NULL"):
        return None
    if raw.startswith('"') and raw.endswith('"') and len(raw) >= 2:
        try:
            return json.loads(raw)
        except ValueError:
            return raw[1:-1]
    if raw.startswith("'") and raw.endswith("'") and len(raw) >= 2:
        return raw[1:-1].replace("''", "'")
    if raw.startswith("[") and raw.endswith("]"):
        return [scalar(item) for item in _split_flow(raw[1:-1])]
    if raw.lower() in _BOOLS:
        return _BOOLS[raw.lower()]
    if _INT.fullmatch(raw):
        return int(raw)
    if _DATE.fullmatch(raw):
        try:
            return date.fromisoformat(raw)
        except ValueError:
            return raw
    if _DATETIME.fullmatch(raw):
        try:
            return datetime.fromisoformat(raw.replace("t", "T").replace("T", " "))
        except ValueError:
            return raw
    return raw


def _join(pieces: list[str]) -> str:
    """Une un valor partido en varias líneas como hace YAML: salto → espacio,
    línea vacía → salto de línea, `\\` al final (entre comillas dobles) → nada."""
    while pieces and pieces[-1] == "":
        pieces = pieces[:-1]
    out, after_blank = "", False
    for i, piece in enumerate(pieces):
        if i == 0:
            out = piece
        elif piece == "":
            out += "\n"
            after_blank = True
        elif after_blank:
            out += piece
            after_blank = False
        elif out.endswith("\\") and out.startswith('"'):
            out = out[:-1] + piece
        else:
            out += " " + piece
    return out


def parse(text: str) -> dict:
    data: dict = {}
    key = None
    pieces: list[str] = []  # valor de la clave actual (puede ocupar varias líneas)
    items: list[list[str]] | None = None  # lista en bloque: trozos de cada elemento

    anchors: dict = {}

    def value_of(raw: str):
        """Valor con soporte de anclas de YAML (`&id001 valor` / `*id001`)."""
        raw = _strip_comment(raw)
        if raw.startswith("*") and raw[1:] in anchors:
            return anchors[raw[1:]]
        name = None
        if raw.startswith("&") and " " in raw:
            name, raw = raw[1:].split(" ", 1)
        value = scalar(raw)
        if name:
            anchors[name] = value
        return value

    def flush():
        if key is None:
            return
        if items is not None:
            data[key] = [value_of(_join(item)) for item in items]
        else:
            data[key] = value_of(_join(pieces))

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            if items:
                items[-1].append("")
            elif pieces:
                pieces.append("")
            continue
        if stripped.startswith("#") and not (line[0] in " \t" and (pieces or items)):
            continue
        if key is not None and not pieces and (stripped.startswith("- ") or stripped == "-"):
            items = items if items is not None else []
            items.append([stripped[1:].strip()])
            continue
        if line[0] in " \t" and key is not None:
            if items:
                items[-1].append(stripped)  # continuación de un elemento largo
            else:
                pieces.append(stripped)  # continuación de un texto largo
            continue
        if ":" in line:
            flush()
            k, _, rest = line.partition(":")
            key, items = k.strip(), None
            rest = rest.strip()
            pieces = [rest] if rest and not rest.startswith("#") else []
    flush()
    return data


def _needs_quotes(value: str) -> bool:
    if not value or value != value.strip() or "\n" in value:
        return True
    if not _PLAIN_SAFE.fullmatch(value):
        return True
    if value.lower() in _YAML_WORDS or _FLOAT.fullmatch(value) or _NUMBERISH.fullmatch(value):
        return True
    return scalar(value) != value


def _quote(text: str) -> str:
    printable = all(ch == " " or ch.isprintable() for ch in text)
    return json.dumps(text, ensure_ascii=not printable)


def _dump_value(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, datetime):
        return value.replace(microsecond=0).isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        parts = []
        for item in value:
            text = str(item)
            parts.append(_quote(text) if _needs_quotes(text) else text)
        return "[" + ", ".join(parts) + "]"
    text = str(value)
    return _quote(text) if _needs_quotes(text) else text


def dump(data: dict) -> str:
    lines = []
    for key, value in data.items():
        rendered = _dump_value(value)
        lines.append(f"{key}: {rendered}" if rendered else f"{key}:")
    return "\n".join(lines) + "\n"
