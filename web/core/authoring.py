"""
Saving what a teacher types in the task editor.

The package on disk stays the source of truth: the editor changes a copy of it
and installs that copy through import_package, so a task written in the browser
passes exactly the checks an uploaded one does.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings

from .models import Problem
from .packages import RESERVED_CODES, PackageError, import_package
from .pictures import latin

# A longer test is listed by name and kept as it is, not put in a text box.
EDITABLE_BYTES = 20_000

def make_code(title: str) -> str:
    """A free problem code from a title: "Άθροισμα ψηφίων" -> athroisma-psifion."""
    base = latin(title)[:40].strip("-") or "task"
    code, n = base, 2
    while (Problem.objects.filter(code__iexact=code).exists()
           or (settings.PROBLEM_ROOT / code).exists() or code in RESERVED_CODES):
        code, n = f"{base}-{n}", n + 1
    return code


def read_spec(problem) -> dict:
    try:
        spec = json.loads((problem.package_dir / "problem.json")
                          .read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        spec = {}
    return spec if isinstance(spec, dict) else {}


def save_settings(problem) -> None:
    """Write title and limits from the database row to problem.json."""
    spec = read_spec(problem) or {
        "checker": {"type": "token"},
        "subtasks": [{"index": 1, "points": 100, "aggregation": "min", "tests": []}]}
    spec.update(code=problem.code, title=problem.title, title_el=problem.title_el,
                difficulty=problem.difficulty,
                time_limit=problem.time_limit, memory_limit_mb=problem.memory_limit_mb,
                tags=[tag.slug for tag in problem.tags.all()],
                    chapters=problem.places)
    (problem.package_dir / spec.get("tests_dir", "tests")).mkdir(parents=True, exist_ok=True)
    partial = problem.package_dir / "problem.json.new"
    partial.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    partial.replace(problem.package_dir / "problem.json")


@dataclass
class EditTest:
    name: str = ""                # of a test already on disk, if it is one
    input: str = ""
    output: str = ""
    size: int = 0                 # non-zero when too long to edit here

    @property
    def size_kb(self) -> int:
        return max(1, self.size // 1024)


@dataclass
class Group:
    points: float = 100.0
    aggregation: str = "min"
    tests: list[EditTest] = field(default_factory=list)


def is_simple(spec: dict) -> bool:
    """Whether the test page can show this package without losing anything."""
    names = [n for s in spec.get("subtasks") or [] for n in s.get("tests", [])]
    return len(names) == len(set(names))


def load_groups(problem) -> list[Group]:
    spec = read_spec(problem)
    folder = problem.package_dir / spec.get("tests_dir", "tests")
    subtasks = spec.get("subtasks") or [
        {"points": 100, "tests": sorted(p.stem for p in folder.glob("*.in"))}]
    groups = []
    for subtask in subtasks:
        group = Group(float(subtask.get("points", 0)), subtask.get("aggregation", "min"))
        for name in subtask.get("tests", []):
            paths = folder / f"{name}.in", folder / f"{name}.ans"
            size = sum(p.stat().st_size for p in paths if p.exists())
            if size > EDITABLE_BYTES:
                group.tests.append(EditTest(name=name, size=size))
            else:
                group.tests.append(EditTest(name, *(
                    p.read_text(encoding="utf-8-sig", errors="replace") if p.exists() else ""
                    for p in paths)))
        groups.append(group)
    return groups


def points_for_nothing(problem) -> float:
    """What a program that prints nothing would score.

    Some tasks rightly expect no output for some inputs ("print a message if
    the numbers are equal"). When each test gives a share of the points, an
    empty program then collects them, which a teacher seldom intends.
    """
    spec = read_spec(problem)
    if (spec.get("checker") or {}).get("type", "token") == "custom":
        return 0.0
    folder = problem.package_dir / spec.get("tests_dir", "tests")

    def is_blank(name) -> bool:
        path = folder / f"{name}.ans"
        try:
            return path.stat().st_size <= 64 and not path.read_bytes().strip()
        except OSError:
            return False

    total = 0.0
    for subtask in spec.get("subtasks") or []:
        blank = [is_blank(name) for name in subtask.get("tests", [])]
        if not blank:
            continue
        points = float(subtask.get("points", 0))
        if subtask.get("aggregation", "min") == "sum":
            total += points * sum(blank) / len(blank)
        elif all(blank):
            total += points
    return round(total, 2)


def _text(value: str) -> str:
    value = value.replace("\r\n", "\n").rstrip()
    return value + "\n" if value else ""


def save_groups(problem, groups: list[Group]) -> list[str]:
    """Replace the tests. Returns warnings; raises PackageError."""
    spec = read_spec(problem)
    old_folder = problem.package_dir / spec.get("tests_dir", "tests")
    staging = Path(tempfile.mkdtemp(prefix="oj-edit-"))
    try:
        root = staging / "package"
        if problem.package_dir.exists():
            shutil.copytree(problem.package_dir, root,
                            ignore=lambda d, names: names if Path(d) == old_folder else [])
        folder = root / spec.get("tests_dir", "tests")
        folder.mkdir(parents=True, exist_ok=True)
        count, subtasks = 0, []
        for index, group in enumerate(groups, 1):
            names = []
            for test in group.tests:
                count += 1
                name = f"{count:02d}"
                names.append(name)
                if test.size:
                    for suffix in (".in", ".ans"):
                        source = old_folder / (test.name + suffix)
                        if not source.exists():
                            raise PackageError(f"test {test.name} no longer exists.")
                        shutil.copyfile(source, folder / (name + suffix))
                else:
                    (folder / f"{name}.in").write_text(_text(test.input), encoding="utf-8")
                    (folder / f"{name}.ans").write_text(_text(test.output), encoding="utf-8")
            subtasks.append({"index": index, "points": group.points,
                             "aggregation": group.aggregation, "tests": names})
        spec["subtasks"] = subtasks
        # From the site, not from the old file: an administrator may have changed
        # the tags there, and the import below would put the old ones back.
        spec.update(code=problem.code, title=problem.title, title_el=problem.title_el,
                    tags=[tag.slug for tag in problem.tags.all()],
                    chapters=problem.places)
        (root / "problem.json").write_text(
            json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        # Not `limited`: the limits in the file were checked when they were set,
        # and may have been raised for this task by an administrator.
        _, warnings, _ = import_package(root, code=problem.code)
        # Statement files travel with the package but the site's own text wins;
        # saying so after every save would only confuse.
        return [w for w in warnings if not w.startswith("statement")]
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def replace_tests(problem, pairs: list[tuple[bytes, bytes]]) -> list[str]:
    """Replace every test with these, all in one group of 100 points."""
    spec = read_spec(problem)
    tests = spec.get("tests_dir", "tests")
    old_folder = problem.package_dir / tests
    staging = Path(tempfile.mkdtemp(prefix="oj-edit-"))
    try:
        root = staging / "package"
        if problem.package_dir.exists():
            shutil.copytree(problem.package_dir, root,
                            ignore=lambda d, names: names if Path(d) == old_folder else [])
        (root / tests).mkdir(parents=True, exist_ok=True)
        names = []
        for number, (given, expected) in enumerate(pairs, 1):
            names.append(f"{number:02d}")
            (root / tests / f"{number:02d}.in").write_bytes(given.replace(b"\r\n", b"\n"))
            (root / tests / f"{number:02d}.ans").write_bytes(expected.replace(b"\r\n", b"\n"))
        spec.update(code=problem.code, title=problem.title, title_el=problem.title_el,
                    tags=[tag.slug for tag in problem.tags.all()],
                    chapters=problem.places,
                    subtasks=[{"index": 1, "points": 100, "aggregation": "min", "tests": names}])
        (root / "problem.json").write_text(
            json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        _, warnings, _ = import_package(root, code=problem.code)
        return [w for w in warnings if not w.startswith("statement")]
    finally:
        shutil.rmtree(staging, ignore_errors=True)
