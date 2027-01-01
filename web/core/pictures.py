"""
Pictures in statements.

They live in the problem's own package, in images/, so they follow it when the
code changes, when the package is copied or backed up, and when the problem is
deleted. A statement names one without a path, ![](lock.png), and the address
is filled in when the statement is shown. They are served by a view and not as
static files, because a contest problem's picture is as secret as its text.
"""

from __future__ import annotations

import re
import unicodedata

from django.utils.translation import gettext as _

MAX_BYTES = 2 * 1024 * 1024
MAX_PICTURES = 20
NAME = r"[a-z0-9][a-z0-9_-]{0,59}\.(?:png|jpg|jpeg|gif|webp)"
NAME_RE = re.compile(NAME)
TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
         "gif": "image/gif", "webp": "image/webp"}

_GREEK = dict(zip("αβγδεζηθικλμνξοπρσςτυφχψω",
                  "a v g d e z i th i k l m n x o p r s s t y f ch ps o".split()))


def fold(text: str) -> str:
    """Lower case without accents, for comparing: "Κλειδαριά" -> "κλειδαρια"."""
    return "".join(c for c in unicodedata.normalize("NFD", text.lower())
                   if not unicodedata.combining(c)).replace("ς", "σ")


def latin(text: str) -> str:
    """"Άθροισμα ψηφίων" -> "athroisma-psifion"."""
    plain = fold(text).replace("ου", "ou")
    return re.sub(r"[^a-z0-9]+", "-", "".join(_GREEK.get(c, c) for c in plain)).strip("-")


def kind(data: bytes) -> str | None:
    """The extension for what the file really is, whatever it is called."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def folder(problem):
    return problem.package_dir / "images"


def names(problem) -> list[str]:
    return sorted(p.name for p in folder(problem).glob("*") if NAME_RE.fullmatch(p.name))


def save(problem, uploads) -> list[str]:
    """Store uploaded files; returns what was wrong, in the visitor's language."""
    errors = []
    for upload in uploads:
        if upload.size > MAX_BYTES:
            errors.append(_("%(name)s is too large. A picture may be up to 2 MB.")
                          % {"name": upload.name})
            continue
        data = upload.read()
        found = kind(data)
        if found is None:
            errors.append(_("%(name)s is not a PNG, JPG, GIF or WebP picture.")
                          % {"name": upload.name})
            continue
        # The page has already chosen a valid name and written it in the text,
        # so a valid name is kept exactly as it is.
        name = upload.name
        if not NAME_RE.fullmatch(name):
            name = f"{latin(name.rsplit('.', 1)[0])[:60].strip('-') or 'picture'}.{found}"
        if len(names(problem)) >= MAX_PICTURES and name not in names(problem):
            errors.append(_("At most %(n)d pictures are allowed.") % {"n": MAX_PICTURES})
            break
        folder(problem).mkdir(parents=True, exist_ok=True)
        (folder(problem) / name).write_bytes(data)
    return errors


def remove(problem, wanted) -> None:
    for name in set(wanted) & set(names(problem)):
        (folder(problem) / name).unlink(missing_ok=True)


_LOCAL = re.compile(rf'(<img\b[^>]*?\bsrc=")(?:\./)?(?:images/)?({NAME})(")')


def used_in(html: str) -> set[str]:
    return {m[2] for m in _LOCAL.finditer(html)}


def link(html: str, base: str) -> str:
    """Give the pictures of a rendered statement their addresses."""
    return _LOCAL.sub(lambda m: f"{m[1]}{base}{m[2]}{m[3]}", html)
