"""
Importing problem packages.

A package is a zip (or a directory) containing:

    problem.json
    tests/01.in  tests/01.ans  ...
    checker/checker.cpp        (optional)
    statement.html             (optional; Greek welcome)

Import validates before it writes anything. The failure mode worth guarding
against is a package that imports cleanly and *then* turns out to reference a
test file that doesn't exist -- because you find that out mid-contest, on a
student's submission, as a Judge Error.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from judge.checkers import CHECKERS

from . import pictures


class PackageError(Exception):
    """Raised with a human-readable explanation of what is wrong."""


# Addresses under /teacher/tasks/ that are pages of their own.
RESERVED_CODES = {"new", "upload", "bulk"}


def _check_code(code) -> None:
    if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", code):
        raise PackageError("the problem code may contain only letters a-z, digits, - and _.")
    if code.lower() in RESERVED_CODES:
        raise PackageError(f"{code!r} cannot be used as a problem code.")


# What a teacher's package may ask of the shared judge. Administrators, who can
# change anything on the server anyway, are not limited.
MAX_TIME_LIMIT = 10.0
MAX_MEMORY_MB = 1024
MAX_TESTS = 200
MAX_UNPACKED_BYTES = 200 * 1024 * 1024
MAX_FILES = 1000


def _check_limits(spec: dict) -> None:
    def number(value, low, high, what):
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not low <= value <= high:
            raise PackageError(f"{what} must be a number from {low:g} to {high:g}.")

    number(spec.get("time_limit", 1.0), 0.1, MAX_TIME_LIMIT, "time_limit")
    number(spec.get("memory_limit_mb", 256), 16, MAX_MEMORY_MB, "memory_limit_mb")
    number((spec.get("checker") or {}).get("timeout", 10), 0.1, 30, "checker timeout")
    for override in (spec.get("language_overrides") or {}).values():
        number(override.get("time_multiplier", 1), 0.1, 10, "time_multiplier")
        number(override.get("memory_extra_mb", 0), 0, MAX_MEMORY_MB, "memory_extra_mb")
    if spec["_stats"]["test_count"] > MAX_TESTS:
        raise PackageError(f"at most {MAX_TESTS} tests are allowed.")


def _fingerprint(root: Path) -> str:
    """Changes when anything that affects grading does."""
    digest = hashlib.sha256()
    try:
        spec = json.loads((root / "problem.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return ""
    kept = {k: v for k, v in spec.items() if k not in ("title", "title_el", "difficulty", "tags", "code", "chapters")}
    digest.update(json.dumps(kept, sort_keys=True).encode())
    for folder in (spec.get("tests_dir", "tests"), "checker"):
        for path in sorted((root / folder).glob("*")):
            if path.suffix in (".in", ".ans", ".cpp", ".h"):
                digest.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def _validate(root: Path) -> dict:
    spec_path = root / "problem.json"
    if not spec_path.exists():
        raise PackageError("problem.json not found at the top level of the package. "
                           "Zip the *contents* of the problem folder, not the folder.")
    try:
        spec = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise PackageError(f"problem.json is not valid JSON: {exc}") from exc

    if not isinstance(spec, dict) or not spec.get("code"):
        raise PackageError('problem.json must contain a "code" field.')
    # The code becomes a directory name and the other two are paths inside the
    # package, so none of them may point anywhere else.
    _check_code(spec["code"])
    for relative in (spec.get("tests_dir", "tests"),
                     (spec.get("checker") or {}).get("source", "checker/checker.cpp")):
        if not (root / str(relative)).resolve().is_relative_to(root.resolve()):
            raise PackageError(f"path outside the package: {relative}")

    tests_dir = root / spec.get("tests_dir", "tests")
    if not tests_dir.is_dir():
        raise PackageError(f"tests directory {tests_dir.name!r} not found.")

    checker = spec.get("checker", {"type": "token"})
    if checker.get("type") not in CHECKERS:
        raise PackageError(f"unknown checker type {checker.get('type')!r}; "
                           f"expected one of {sorted(CHECKERS)}")
    if checker.get("type") == "custom":
        source = root / checker.get("source", "checker/checker.cpp")
        if not source.exists():
            raise PackageError(f"custom checker source not found: {source.name}")

    available = {p.stem for p in tests_dir.glob("*.in")}
    if not available:
        raise PackageError("no .in files found in the tests directory.")

    subtasks = spec.get("subtasks")
    if not subtasks:
        subtasks = [{"index": 1, "points": 100, "aggregation": "min",
                     "tests": sorted(available)}]

    seen: set[str] = set()
    for subtask in subtasks:
        for field in ("index", "points", "tests"):
            if field not in subtask:
                raise PackageError(f"subtask is missing {field!r}: {subtask}")
        if subtask.get("aggregation", "min") not in ("min", "sum"):
            raise PackageError(f"subtask {subtask['index']}: aggregation must be "
                               f"'min' or 'sum'")
        for name in subtask["tests"]:
            if name not in available:
                raise PackageError(f"subtask {subtask['index']} references test "
                                   f"{name!r} but {name}.in does not exist.")
            if not (tests_dir / f"{name}.ans").exists():
                raise PackageError(f"test {name}.in has no matching {name}.ans")
            seen.add(name)

    for picture in (root / "images").glob("*"):
        if not pictures.NAME_RE.fullmatch(picture.name) \
                or pictures.kind(picture.read_bytes()[:16]) is None:
            raise PackageError(f"images/{picture.name}: pictures must be PNG, JPG, GIF or WebP, "
                               "named with small Latin letters, digits, - and _.")

    orphans = sorted(available - seen)
    spec["_stats"] = {
        "test_count": len(seen),
        "subtask_count": len(subtasks),
        "max_score": sum(float(s["points"]) for s in subtasks),
        "orphan_tests": orphans,
    }
    return spec


def import_package(archive: Path | str, *, code: str | None = None,
                   replace: bool = True, owner=None,
                   limited: bool = False) -> "tuple":
    """
    Validate a package and install it under PROBLEM_ROOT.

    Returns (problem, warnings, notes). Warnings are things that may be
    wrong; notes are things that happened. Mixing them trains people to
    ignore both.

    `owner` is set only on a problem this call creates. `limited` applies the
    limits for teachers' packages.
    """
    from .models import Problem  # local import: avoids app-loading order issues

    archive = Path(archive)
    staging = Path(tempfile.mkdtemp(prefix="oj-import-"))
    try:
        if archive.is_dir():
            source_root = archive
        else:
            with zipfile.ZipFile(archive) as zf:
                _safe_extract(zf, staging, limited=limited)
            source_root = staging
            # tolerate a single wrapping directory
            if not (source_root / "problem.json").exists():
                entries = [p for p in source_root.iterdir() if p.is_dir()]
                if len(entries) == 1 and (entries[0] / "problem.json").exists():
                    source_root = entries[0]

        spec = _validate(source_root)
        if limited:
            _check_limits(spec)
        stats = spec.pop("_stats")
        problem_code = code or spec["code"]
        _check_code(problem_code)
        if not replace and Problem.objects.filter(code=problem_code).exists():
            raise PackageError(f"problem {problem_code!r} already exists.")

        target = settings.PROBLEM_ROOT / problem_code
        # Importing a directory that already *is* the installed package would
        # otherwise delete the source and then fail to copy it. Found the
        # expensive way; the guard stays.
        tests_changed = True
        if source_root.resolve() == target.resolve():
            pass
        else:
            if target.exists():
                if not replace:
                    raise PackageError(f"problem {problem_code!r} already exists.")
                tests_changed = _fingerprint(target) != _fingerprint(source_root)
            # A new zip of tests should not cost the statement its pictures.
            kept = target / "images"
            if kept.is_dir() and not (source_root / "images").exists():
                if archive.is_dir():            # not ours to change
                    shutil.copytree(source_root, staging / "with-pictures")
                    source_root = staging / "with-pictures"
                shutil.copytree(kept, source_root / "images")
            _install(source_root, target)

        problem, _created = Problem.objects.update_or_create(
            code=problem_code,
            defaults={
                "title": spec.get("title", problem_code),
                **_optional(spec),
                "time_limit": float(spec.get("time_limit", 1.0)),
                "memory_limit_mb": int(spec.get("memory_limit_mb", 256)),
                "checker_type": spec.get("checker", {}).get("type", "token"),
                "max_score": stats["max_score"],
                "subtask_count": stats["subtask_count"],
                "test_count": stats["test_count"],
            },
        )
        if _created:
            problem.owner = owner
            problem.save(update_fields=["owner"])
        elif tests_changed:
            problem.tests_changed_at = timezone.now()
            problem.save(update_fields=["tests_changed_at"])
        warnings = []
        warnings.extend(_apply_tags(problem, spec))
        warnings.extend(_apply_places(problem, spec))
        if stats["orphan_tests"]:
            warnings.append(
                f"{len(stats['orphan_tests'])} test file(s) exist but are not listed "
                f"in any subtask and will never run: "
                f"{', '.join(stats['orphan_tests'][:8])}"
                + (" ..." if len(stats["orphan_tests"]) > 8 else "")
            )
        if abs(stats["max_score"] - 100.0) > 1e-9:
            warnings.append(f"subtask points total {stats['max_score']:g}, not 100.")
        statement_warnings, notes = _import_statements(problem, target)
        warnings.extend(statement_warnings)
        return problem, warnings, notes
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _optional(spec: dict) -> dict:
    """Fields a package may leave out, in which case the site's value stays."""
    from .models import Problem

    found = {}
    if isinstance(spec.get("title_el"), str):
        found["title_el"] = spec["title_el"][:200]
    if spec.get("difficulty") in Problem.Difficulty.values:
        found["difficulty"] = spec["difficulty"]
    return found


def _install(source: Path, target: Path) -> None:
    """Put a package in place by renaming, not by copying over it.

    A worker may be grading this very problem. This way it finds the old
    package or the new one, and never a half-copied mixture of the two.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    fresh = Path(tempfile.mkdtemp(prefix=f".{target.name}-new-", dir=target.parent))
    old = fresh.with_name(fresh.name + "-old")
    try:
        shutil.copytree(source, fresh, dirs_exist_ok=True)
        fresh.chmod(0o755)
        if target.exists():
            target.rename(old)
        try:
            fresh.rename(target)
        except OSError:
            if old.exists():
                old.rename(target)
            raise
    finally:
        shutil.rmtree(fresh, ignore_errors=True)
        shutil.rmtree(old, ignore_errors=True)


def _apply_tags(problem, spec: dict) -> list[str]:
    """Set the problem's tags from problem.json's optional "tags" list.

    Entries match an existing tag by slug or name, case-insensitively
    ("loops", "2d-arrays", "if...else"). Unknown entries are reported, not
    created, so a typo cannot quietly add a near-duplicate tag. A package
    without a "tags" key leaves the tags chosen in the admin alone.
    """
    from .models import Tag

    if "tags" not in spec:
        return []
    wanted = spec["tags"]
    if not isinstance(wanted, list) or not all(isinstance(t, str) for t in wanted):
        return ['"tags" in problem.json must be a list of strings; tags left unchanged.']
    tags, unknown = [], []
    for entry in wanted:
        key = entry.strip().lower()
        match = next((t for t in Tag.objects.all()
                      if key in (t.slug.lower(), t.name.lower())), None)
        (tags.append(match) if match else unknown.append(entry))
    problem.tags.set(tags)
    if unknown:
        return [f"unknown tag(s) ignored: {', '.join(unknown)}. "
                "Add them under Admin → Tags first, or fix the spelling."]
    return []


def _apply_places(problem, spec: dict) -> list[str]:
    """File the problem under problem.json's optional "chapters" list.

    Like the tags: unknown entries are reported, and without the key whatever
    was chosen on the site stays.
    """
    if "chapters" not in spec:
        return []
    wanted = spec["chapters"]
    if not isinstance(wanted, list):
        return ['"chapters" in problem.json must be a list; left unchanged.']
    unknown = problem.set_places(wanted[:20])
    return [f"unknown class or chapter ignored: {', '.join(unknown)}."] if unknown else []


def _safe_extract(zf: zipfile.ZipFile, destination: Path, *, limited: bool = False) -> None:
    """Extract, refusing absolute paths and ../ traversal (zip-slip)."""
    destination = destination.resolve()
    if limited and (len(zf.infolist()) > MAX_FILES or
                    sum(m.file_size for m in zf.infolist()) > MAX_UNPACKED_BYTES):
        raise PackageError("the package is too large.")
    for member in zf.infolist():
        target = (destination / member.filename).resolve()
        if not target.is_relative_to(destination):
            raise PackageError(f"refusing unsafe path in archive: {member.filename}")
    zf.extractall(destination)


# Recognised statement filenames inside a package. Language is taken from the
# suffix; a bare `statement.md` is assumed Greek, since that is what these are
# usually written in first.
_STATEMENT_PATTERNS = [
    ("statement.el.md", "el", "md"), ("statement.en.md", "en", "md"),
    ("statement.el.html", "el", "html"), ("statement.en.html", "en", "html"),
    ("statement.md", "el", "md"), ("statement.html", "el", "html"),
]
_PDF_PATTERNS = [("statement.el.pdf", "el"), ("statement.en.pdf", "en"),
                 ("statement.pdf", "el")]


def _import_statements(problem, package_dir: Path) -> list[str]:
    """
    Pick up statement bodies and PDFs shipped inside a package.

    An existing statement that a teacher has edited in the admin is never
    overwritten by a re-import: re-importing usually means the *tests*
    changed, and silently reverting someone's wording edits would be a nasty
    surprise. The warning says so explicitly.
    """
    from django.core.files import File

    from .models import Statement

    warnings: list[str] = []
    notes: list[str] = []
    seen: set[str] = set()

    for filename, language, body_format in _STATEMENT_PATTERNS:
        source = package_dir / filename
        if not source.exists() or language in seen:
            continue
        seen.add(language)
        existing = Statement.objects.filter(problem=problem, language=language).first()
        if existing and existing.body.strip():
            warnings.append(f"{filename} was not imported: a {language} "
                            f"statement already exists and your edits were kept.")
            continue
        Statement.objects.update_or_create(
            problem=problem, language=language,
            defaults={"body": source.read_text(encoding="utf-8-sig"),
                      "body_format": body_format,
                      "is_default": not Statement.objects.filter(
                          problem=problem, is_default=True).exclude(
                          language=language).exists()},
        )
        notes.append(f"imported {filename} as the {language} statement.")

    for filename, language in _PDF_PATTERNS:
        source = package_dir / filename
        if not source.exists():
            continue
        statement, _ = Statement.objects.get_or_create(
            problem=problem, language=language,
            defaults={"is_default": not Statement.objects.filter(
                problem=problem, is_default=True).exists()})
        if statement.pdf:
            continue
        with source.open("rb") as handle:
            statement.pdf.save(f"{language}.pdf", File(handle), save=True)
        notes.append(f"imported {filename}.")

    return warnings, notes


# --- a zip with nothing but tests ----------------------------------------------

def loose_tests(archive: Path) -> list[tuple[bytes, bytes]] | None:
    """(input, expected output) pairs from a zip without a problem.json.

    Knows 01.in with 01.ans or 01.out, HackerRank's input/input00.txt with
    output/output00.txt, and equal names in folders input and output. None if
    the zip has a problem.json, which makes it a full package.
    """
    with zipfile.ZipFile(archive) as zf:
        files = [m for m in zf.infolist() if not m.is_dir()
                 and not m.filename.startswith("__MACOSX/")
                 and not Path(m.filename).name.startswith(".")]
        if any(Path(m.filename).name == "problem.json" for m in files):
            return None
        if len(files) > MAX_FILES or sum(m.file_size for m in files) > MAX_UNPACKED_BYTES:
            raise PackageError("the package is too large.")
        given, expected, other = {}, {}, []
        for member in files:
            path = Path(member.filename)
            stem, suffix, parent = path.stem.lower(), path.suffix.lower(), path.parent.name.lower()
            named = re.fullmatch(r"(input|output)[_-]?(\w+)", stem)
            if suffix == ".in":
                given[stem] = member
            elif suffix in (".ans", ".out", ".sol"):
                expected[stem] = member
            elif named:
                (given if named[1] == "input" else expected)[named[2]] = member
            elif parent in ("input", "in", "inputs"):
                given[stem] = member
            elif parent in ("output", "out", "outputs"):
                expected[stem] = member
            else:
                other.append(path.name)
        alone = sorted(given.keys() ^ expected.keys())
        if not given or alone:
            raise PackageError("no tests were recognised. Use 01.in with 01.ans, or "
                               "input00.txt with output00.txt." if not given else
                               f"tests without a partner file: {', '.join(alone[:8])}")
        if len(given) > MAX_TESTS:
            raise PackageError(f"at most {MAX_TESTS} tests are allowed.")

        def natural(key):
            return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", key)]
        return [(zf.read(given[key]), zf.read(expected[key]))
                for key in sorted(given, key=natural)]


# --- many packages at once -------------------------------------------------------

MAX_BULK_BYTES = 2 * 1024 * 1024 * 1024


def import_many(source: Path, owner) -> list[dict]:
    """Import every package in a folder or zip, as private problems.

    A package is a folder with a problem.json or a zip of its own. A code that
    exists is skipped, never replaced. One bad package does not stop the rest.
    Returns one {"name", "status", "problem", "notes"} each; status is "added",
    "skipped" or "failed".
    """
    from . import solutions
    from .models import Problem

    source = Path(source)
    staging = Path(tempfile.mkdtemp(prefix="oj-bulk-"))
    report = []
    try:
        root = source
        if source.is_file():
            with zipfile.ZipFile(source) as zf:
                if sum(m.file_size for m in zf.infolist()) > MAX_BULK_BYTES:
                    raise PackageError("the zip is too large. Split it into smaller ones.")
                _safe_extract(zf, staging)
            root = staging
        found = sorted({p.parent for p in root.rglob("problem.json")}
                       | {p for p in root.rglob("*.zip") if "__MACOSX" not in p.parts})
        if not found:
            raise PackageError("there are no problem packages in it.")
        for package in found:
            name = str(package.relative_to(root)) if package != root else source.stem
            entry = {"name": name, "status": "failed", "problem": None, "notes": []}
            report.append(entry)
            try:
                code = _code_of(package)
                existing = Problem.objects.filter(code=code).first()
                if existing is not None:
                    entry.update(status="skipped", notes=[f"the code {code!r} already exists."])
                    # Solutions can follow later, for tasks imported without one.
                    if existing.model_solution is None and package.is_dir() \
                            and solutions.use_from_package(existing, owner, package):
                        entry.update(problem=existing, notes=["only its model solution was added."])
                    continue
                problem, warnings, _notes = import_package(package, replace=False, owner=owner)
            except (PackageError, zipfile.BadZipFile, ValueError, TypeError, AttributeError,
                    KeyError, OSError) as exc:
                entry["notes"] = [str(exc) if isinstance(exc, PackageError)
                                  else f"{type(exc).__name__}: {exc}"]
            else:
                solutions.use_from_package(problem, owner, problem.package_dir)
                entry.update(status="added", problem=problem, notes=warnings)
        return report
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _code_of(package: Path) -> str:
    if package.is_dir():
        text = (package / "problem.json").read_bytes()
    else:
        with zipfile.ZipFile(package) as zf:
            inside = sorted((n for n in zf.namelist() if Path(n).name == "problem.json"), key=len)
            if not inside:
                raise PackageError("problem.json not found.")
            text = zf.read(inside[0])
    spec = json.loads(text.decode("utf-8-sig"))
    return str(spec.get("code", "")) if isinstance(spec, dict) else ""
