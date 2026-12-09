"""Readable print names for people, never for identity (#2039).

A print often reaches a page or a chat under a raw file name: the printer
reports the uploaded name (``<title slug>_<plate stem>_<sha256>.gcode``),
a slicer appends its own settings suffix, the chat gateway's cache adds a
prefix. This module turns those into one label, locally and
deterministically. It is display only: nothing here renames a file, and
no caller may match, bind or pick a print by the label. Every lookup,
control and record keeps the exact file name and job identity, and the
original base name stays available (:attr:`PrintName.original`) for
details and diagnosis.

The order is the title first (a model page's title, a job's or a
record's own title), then the file's base name, then a neutral label
("Print #12", "Untitled print · Plate 2"). Only noise this module
recognizes is removed: a folder, the cache prefix, a print or model file
extension, a hash, a timestamp, and a slicer's trailing layer, material,
printer and print-time suffix. Words in any language, dimensions,
revisions and the plate number stay.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

MAX_CHARS = 80
UNTITLED = "Untitled print"

# A letter or digit on that side ends the match; an underscore is a separator.
_L = r"(?<![^\W_])"
_R = r"(?![^\W_])"

# A drive or root prefix, two or more separators, or a separator before a
# model/G-code file name: "A/B bracket" is a title, "/data/x/part.gcode" is a path.
_PATH_LIKE = re.compile(
    r"^(?:[A-Za-z]:[\\/]|[\\/]|~[\\/]|\.{1,2}[\\/])|[\\/].*[\\/]"
    r"|[\\/][^\\/]*\.(?:gcode|bgcode|3mf|stl|obj|step|stp)$", re.IGNORECASE)
# The chat gateway's cache name for a dropped file (upload_collection.display_name).
_CACHE_PREFIX = re.compile(r"^doc_[0-9a-f]{12}_", re.IGNORECASE)
_EXTENSION = re.compile(r"\.(?:gcode|bgcode|gco|3mf|stl|obj|step|stp|amf|ply|json|ufp|zip)$",
                        re.IGNORECASE)
# A UUID, a hex run of 32 or more (MD5, SHA-1, SHA-256), or a shorter hex token
# of 8 or more that mixes digits and letters (a short hash). Hex words with no
# digit ("deadbeef") and plain numbers stay.
_HASH = re.compile(
    _L + r"(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{32,}"
    r"|(?=[0-9a-f]*[0-9])(?=[0-9a-f]*[a-f])[0-9a-f]{8,31})" + _R, re.IGNORECASE)
# A date with an optional time of day (20241105_143022, 2024-11-05T14-30-22),
# or a Unix time in seconds or milliseconds. A bare year stays.
_STAMP = re.compile(
    _L + r"(?:(?:19|20)\d{2}([-_.]?)(?:0[1-9]|1[0-2])\1(?:0[1-9]|[12]\d|3[01])"
    r"(?:[T_ -]?(?:[01]\d|2[0-3])[-_.:h]?[0-5]\d(?:[-_.:m]?[0-5]\d)?s?)?"
    r"|1\d{9}(?:\d{3})?)" + _R)
_PLATE_IN_FILE = re.compile(_L + r"plate[ _-]?(\d{1,3})" + _R, re.IGNORECASE)
# In a title only the file-stem form counts, so "Plate 2 organizer" stays a title.
_PLATE_IN_TITLE = re.compile(_L + r"plate[_-]?(\d{1,3})" + _R, re.IGNORECASE)
# The slicer output-name suffix (PrusaSlicer and OrcaSlicer defaults): the
# print time anchors it, so a name without one keeps every token.
_PRINT_TIME = re.compile(r"(?:\d+d)?(?:\d+h)?(?:\d+m)?(?:\d+s)?", re.IGNORECASE)
_MATERIAL = re.compile(
    r"(?:PLA|PETG|PET|PCTG|ABS|ASA|TPU|TPE|PA\d*|PC|PVA|BVOH|HIPS|PP|NYLON|PEEK|PEI|CPE|FLEX)"
    r"(?:[+-]?(?:CF|GF|HS|HF|PRO|PLUS|SILK|MATTE)|\+)*", re.IGNORECASE)
# Below one millimeter only: "0.2mm" is a layer height, "120mm" is a dimension.
_LAYER_OR_NOZZLE = re.compile(r"0?\.\d{1,3}(?:mm|n)", re.IGNORECASE)
# What is left when a name held only generated parts.
_GENERIC = frozenset({"untitled", "print", "output", "export", "gcode", "plate", "file",
                      "model", "project", "new project", "job", "object"})
_TRIM = " \t-._,;:·"


@dataclass(frozen=True)
class PrintName:
    """A print's display label, the base name it came from, and where it came from.

    ``source`` is "title", "file" or "neutral". ``original`` is the raw base
    name with control characters dropped and no folder, for a details line
    or a tooltip; it is "" when there was nothing to name.
    """

    label: str
    original: str
    source: str


def _visible(value) -> str:
    """``value`` as one line: NFC, with control, format and separator characters as spaces."""
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFC", str(value))
    return "".join(" " if unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp") else ch
                   for ch in text)


def _base_name(text: str) -> str:
    return text.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def original(value, *, is_file=True) -> str:
    """``value`` as written, for details: no folder, no control characters.

    A file name always loses its folder; a title loses it only when it reads
    as a path, so "A/B bracket" stays whole.
    """
    text = " ".join(_visible(value).split())
    if text and (is_file or _PATH_LIKE.search(text)):
        text = _base_name(text)
    return text.strip()


def _is_setting(token: str) -> bool:
    return bool(_LAYER_OR_NOZZLE.fullmatch(token)
                or all(_MATERIAL.fullmatch(part) for part in re.split(r"[;,]", token)))


def _without_slicer_suffix(tokens: list[str]) -> list[str]:
    """``tokens`` without a trailing slicer settings suffix, when one is recognized."""
    if len(tokens) < 2 or not tokens[-1] or not _PRINT_TIME.fullmatch(tokens[-1]):
        return tokens
    units = len(re.findall(r"[dhms]", tokens[-1], re.IGNORECASE))
    if not units or not tokens[-1][0].isdigit():
        return tokens
    rest = tokens[:-1]
    # PrusaSlicer writes the printer model between the material and the time.
    if len(rest) >= 3 and not _is_setting(rest[-1]) and _is_setting(rest[-2]):
        rest = rest[:-1]
    settings = False
    while len(rest) > 1 and _is_setting(rest[-1]):
        rest = rest[:-1]
        settings = True
    return rest if settings or units >= 2 else tokens


def _clean(value, *, is_file: bool) -> tuple[str, int | None]:
    """(meaningful text, plate number) for one title or file name; ("", plate) when nothing is left."""
    text = " ".join(_visible(value).split())
    if not text:
        return "", None
    if is_file or _PATH_LIKE.search(text):
        text = _base_name(text)
    text = _CACHE_PREFIX.sub("", text.strip())
    while True:
        stripped = _EXTENSION.sub("", text)
        if stripped == text:
            break
        text = stripped
    text = _HASH.sub(" ", text)
    text = _STAMP.sub(" ", text)
    plate = None
    matches = list((_PLATE_IN_FILE if is_file else _PLATE_IN_TITLE).finditer(text))
    if matches:
        plate = int(matches[-1].group(1))
        text = text[:matches[-1].start()] + " " + text[matches[-1].end():]
    tokens = [token.strip() for token in text.split("_") if token.strip()]
    text = " ".join(_without_slicer_suffix(tokens))
    text = re.sub(r"(?:\s*-\s*){2,}", " - ", " ".join(text.split())).strip(_TRIM)
    if not any(ch.isalnum() for ch in text) or text.casefold() in _GENERIC:
        return "", plate
    return text, plate


def _number(value) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def resolve(title=None, filename=None, *, print_number=None) -> PrintName:
    """The display name for one print.

    ``title`` is the print's own title when one is known (a model page's
    title, the job's or the record's title). ``filename`` is the file the
    printer, the slicer or the record names. ``print_number`` only words the
    neutral label. A plate number read from either name is kept as
    " · Plate N".
    """
    shown_title, title_plate = _clean(title, is_file=False)
    shown_file, file_plate = _clean(filename, is_file=True)
    plate = title_plate if title_plate is not None else file_plate
    if shown_title:
        base, source = shown_title, "title"
    elif shown_file:
        base, source = shown_file, "file"
    else:
        number = _number(print_number)
        base, source = (f"Print #{number}" if number else UNTITLED), "neutral"
    suffix = f" · Plate {plate}" if plate is not None else ""
    base = base[:max(1, MAX_CHARS - len(suffix))].rstrip(_TRIM) or base[:1]
    raw = original(filename) or original(title, is_file=False)
    return PrintName(label=base + suffix, original=raw, source=source)


def label(title=None, filename=None, *, print_number=None) -> str:
    """Just the display label of :func:`resolve`."""
    return resolve(title, filename, print_number=print_number).label


_MENTION = re.compile(r"@(?=(?:everyone|here)\b)", re.IGNORECASE)
_ZWSP = "\u200b"


def chat_safe(text) -> str:
    """A label made inert for chat: no mass mention, user or channel mention, masked link
    or attachment marker.

    A zero-width space goes after the character that would start one, so the
    text still reads the same. Chat posts are plain text on Telegram and
    Matrix, so emphasis characters stay as written rather than gaining
    backslashes there. The ``MEDIA:`` rule is bot.rest.inert_media's: the
    chat sender turns a literal backslash-n before ``MEDIA:`` into a line
    break, so a title could otherwise name a file to attach. Core does not
    import the bot layer, so the one replace is repeated here.
    """
    text = _MENTION.sub("@" + _ZWSP, str(text or ""))
    return (text.replace("<@", "<" + _ZWSP + "@").replace("<#", "<" + _ZWSP + "#")
            .replace("](", "]" + _ZWSP + "(").replace("MEDIA:", "MEDIA" + _ZWSP + ":"))


def chat_label(title=None, filename=None, *, print_number=None) -> str:
    """:func:`label` made safe to post in chat (:func:`chat_safe`)."""
    return chat_safe(label(title, filename, print_number=print_number))


__all__ = ("MAX_CHARS", "UNTITLED", "PrintName", "chat_label", "chat_safe", "label",
           "original", "resolve")
