"""The teacher's own solution of a task, run on every test.

It is an ordinary submission that the problem points to, so the judge grades it
like any other and its page shows everything. What is here decides which one it
is, and when it has to be graded again.

Nothing of it is shown to students: see access.can_view_submission.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings

from judge import languages

from .judging import enqueue
from .models import Problem, Submission

# In a package, best first. The language follows from the ending.
NAMES = ("solution.cpp", "solution.py")


def find_in(package: Path) -> tuple[str, str, str] | None:
    """(language, source, file name) of the solution in a package folder."""
    files = [package / name for name in NAMES]
    files += sorted((package / "solutions").glob("*")) if (package / "solutions").is_dir() else []
    for path in files:
        language = languages.guess_from_filename(path.name)
        if language is None or not path.is_file() \
                or path.stat().st_size > settings.MAX_SOURCE_BYTES:
            continue
        try:
            source = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            continue
        if source.strip() and "\0" not in source:
            return language, source, path.name
    return None


def use(problem: Problem, user, language: str, source: str, name: str = "") -> Submission:
    """Make this the model solution and have it graded."""
    current = problem.model_solution
    if current is not None and (current.language, current.source.strip()) == (language, source.strip()):
        check_again(current)
        return current
    solution = Submission.objects.create(user=user, problem=problem, language=language,
                                         source=source, source_name=name[:200])
    _point_to(problem, solution)
    enqueue(solution)
    return solution


def use_from_package(problem: Problem, user, package: Path) -> bool:
    found = find_in(package)
    if found is None or user is None:
        return False
    use(problem, user, *found)
    return True


def _point_to(problem: Problem, solution: Submission) -> None:
    problem.model_solution = solution
    Problem.objects.filter(pk=problem.pk).update(model_solution=solution)


def check_again(solution: Submission) -> None:
    if solution.status != Submission.Status.DONE:
        return
    solution.status, solution.claimed_at = Submission.Status.PENDING, None
    solution.save(update_fields=["status", "claimed_at"])
    enqueue(solution)


def refresh(problem: Problem, *teachers) -> None:
    """Called when a teacher opens the task, after whatever changed it.

    Without a model solution, the newest accepted one by these teachers becomes
    it. If the tests or limits changed since it was graded, it is graded again.
    """
    if problem.model_solution is None:
        solved = problem.submissions.filter(
            user__in=[t for t in teachers if t is not None], contest=None, verdict="AC",
            status=Submission.Status.DONE).order_by("-created_at").first()
        if solved is None:
            return
        _point_to(problem, solved)
    solution = problem.model_solution
    if problem.tests_changed_at and solution.judged_at \
            and solution.judged_at < problem.tests_changed_at:
        check_again(solution)


def summary(problem: Problem) -> dict:
    """For the task page. `state` is none, waiting, good or bad."""
    solution = problem.model_solution
    if solution is None:
        return {"state": "none"}
    if solution.status != Submission.Status.DONE:
        return {"state": "waiting", "solution": solution}
    tests = [test for subtask in solution.subtask_results.prefetch_related("test_results")
             for test in subtask.test_results.all()]
    failed = [test for test in tests if test.verdict not in ("AC", "SK")]
    return {"state": "good" if solution.verdict == "AC" else "bad", "solution": solution,
            "failed": failed[:10], "failed_count": len(failed), "test_count": len(tests)}
