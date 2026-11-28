"""Texto de terceros dentro de lo que la persona pega: se separa de lo que escribió ella con sus palabras.

«Cuéntame tu plan» recibe texto libre y la persona puede pegar un WhatsApp, un correo reenviado o la transcripción de
una captura. Un monto, un destinatario o un umbral que solo aparece ahí lo dijo otro, no ella: el borrador no lo
toma como suyo. La detección es por forma (comillas, `>`, hora entre corchetes, «Mensaje reenviado», «De:»,
«Hola, soy…», «me escribió:», «Nombre: texto»). Falla hacia el lado seguro: si una línea parece de un chat, sus
cifras se descartan y la persona las reescribe; el costo de un falso positivo es escribir una cifra otra vez.
"""

from __future__ import annotations

import re
import unicodedata

_MAX_QUOTE_CHARS = 1500
_MIN_QUOTE_WORDS = 4          # «Mamá» entre comillas es un nombre; una frase entre comillas es un mensaje

_INLINE_QUOTES = (re.compile(r"«[^»]{1,%d}»" % _MAX_QUOTE_CHARS), re.compile(r"“[^”]{1,%d}”" % _MAX_QUOTE_CHARS),
                  re.compile(r'"[^"]{1,%d}"' % _MAX_QUOTE_CHARS))

_QUOTE_LINE = re.compile(r"^\s*[>›»]")
_STAMP_LINE = (re.compile(r"^\s*\[[^\]\n]{0,40}\d{1,2}:\d{2}[^\]\n]{0,20}\]"),
               re.compile(r"^\s*\d{1,2}/\d{1,2}/\d{2,4},?\s+\d{1,2}:\d{2}"),
               re.compile(r"^\s*\d{1,2}:\d{2}(?::\d{2})?\s*(?:am|pm|a\. ?m\.|p\. ?m\.)?\s*[-–—|]"))
# Encabezados de reenvío y correo: lo que sigue (hasta el final) es del otro.
_FORWARD_HEAD = re.compile(
    r"^\s*(?:-{2,}\s*)?(?:mensaje\s+reenviado|reenviado|forwarded(?:\s+message)?|mensaje\s+original|original\s+message"
    r"|de|from|enviado(?:\s+el)?|sent|asunto|subject)\b\s*(?::|-{2,}|$)", re.IGNORECASE)
# Saludo de quien escribe y «me escribió:»: el bloque llega hasta el final del párrafo.
_GREETING = re.compile(r"\b(?:hola|holi|buenas|buenos dias|buen dia|buenas tardes|buenas noches|hey|que tal)\b[,!.\s]*"
                       r"(?:soy|te escribe|le escribe|habla)\b")
_REPORTED = re.compile(r"\b(?:me\s+(?:escribio|mando|dijo|pidio|respondio|contesto|conto)|dice|decia|escribe|manda)\s*:")

_LABELS = frozenset("""ingreso ingresos sueldo salario alquiler renta luz agua gas internet celular telefono ahorro ahorros
reserva colchon umbral apoyo apoyos meta tope plan nota notas obligacion obligaciones gasto gastos objetivo total monto
importante ojo resumen pago pagos corte cortes equipo ejemplo""".split())


def _fold(text: str) -> str:
    """Mismo largo que `text`: así las posiciones del texto plegado sirven sobre el original."""
    out = []
    for ch in text:
        base = unicodedata.normalize("NFD", ch)[:1].casefold()[:1]
        out.append(base if base else " ")
    return "".join(out)


def _paragraph_end(text: str, start: int) -> int:
    blank = re.compile(r"\n\s*\n").search(text, start)
    return blank.start() if blank else len(text)


def _is_chat_line(line: str) -> bool:
    """«Carlos: hola, mándame…»: nombre propio de hasta tres palabras, dos puntos y un texto que empieza con letra."""
    head, sep, rest = line.partition(":")
    name, rest = head.strip(), rest.strip()
    if not sep or not rest or not name or len(name) > 40:
        return False
    tokens = name.split()
    if len(tokens) > 3 or any(ch.isdigit() for ch in name) or not all(t[:1].isupper() for t in tokens):
        return False
    if not (rest[0].isalpha() or rest[0] in "¡¿\"«“'"):
        return False
    folded = _fold(name)
    return folded not in _LABELS and folded.split()[0] not in _LABELS


def split_third_party(text: str) -> tuple[str, str]:
    """(lo que escribió la persona, lo que viene de un tercero): mismo texto con cada parte en blanco donde no aplica."""
    marked = [False] * len(text)

    def mark(start: int, end: int) -> None:
        for i in range(start, min(end, len(text))):
            marked[i] = True

    for pattern in _INLINE_QUOTES:
        for m in pattern.finditer(text):
            if len(m.group().split()) >= _MIN_QUOTE_WORDS:
                mark(m.start(), m.end())

    folded = _fold(text)
    for pattern in (_GREETING,):
        for m in pattern.finditer(folded):
            mark(m.start(), _paragraph_end(text, m.end()))
    for m in _REPORTED.finditer(folded):
        mark(m.end(), _paragraph_end(text, m.end()))

    pos = 0
    for line in text.split("\n"):
        end = pos + len(line)
        flat = folded[pos:end]
        if _QUOTE_LINE.match(line) or any(p.match(line) for p in _STAMP_LINE) or _is_chat_line(line):
            mark(pos, end)
        elif _FORWARD_HEAD.match(flat):
            mark(pos, len(text))
        pos = end + 1

    own = "".join(" " if marked[i] and ch != "\n" else ch for i, ch in enumerate(text))
    quoted = "".join(ch if marked[i] else " " for i, ch in enumerate(text))
    return own, quoted if any(marked) else ""
