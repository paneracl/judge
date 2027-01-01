"""
Who may do what. Every permission rule about problems, submissions and classes
is here, so that there is one place to read and one place to get right.

  administrator  is_staff. Sees and edits everything.
  teacher        has a Teacher row. Edits only the problems they own; sees only
                 their own classes, and of those students only the submissions
                 to the class's tasks.
  student        everyone else who is signed in.
"""

from __future__ import annotations

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.http import Http404

from .models import ClassMember, ClassTask, Contest, Teacher


def is_admin(user) -> bool:
    return user.is_authenticated and user.is_staff


def is_teacher(user) -> bool:
    if not user.is_authenticated:
        return False
    if user.is_staff:
        return True
    if not hasattr(user, "_is_teacher"):
        user._is_teacher = Teacher.objects.filter(user=user).exists()
    return user._is_teacher


def can_edit_problem(user, problem) -> bool:
    """Edit it, publish it, and see its hidden tests."""
    return is_admin(user) or (is_teacher(user) and problem.owner_id == user.pk)


def can_view_problem(user, problem) -> bool:
    """Open it outside a contest."""
    if problem.is_public or can_edit_problem(user, problem):
        return True
    if not user.is_authenticated:
        return False
    tasks = ClassTask.objects.filter(problem=problem)
    return (tasks.filter(classroom__members__student=user).exists()
            or (is_teacher(user) and tasks.filter(classroom__teacher=user).exists()))


def can_view_statement(user, problem) -> bool:
    """Read it anywhere: on its own page or in a contest. For its pictures,
    which have one address for both."""
    return can_view_problem(user, problem) or any(
        contest.can_see_problems(user)
        for contest in Contest.objects.filter(contest_problems__problem=problem))


def can_manage_class(user, classroom) -> bool:
    return is_admin(user) or (is_teacher(user) and classroom.teacher_id == user.pk)


def can_view_submission(user, submission) -> bool:
    if not user.is_authenticated:
        return False
    if user.pk == submission.user_id or user.is_staff:
        return True
    # The model solution, when somebody else wrote it for this teacher's task.
    if submission.problem.model_solution_id == submission.pk \
            and can_edit_problem(user, submission.problem):
        return True
    # A running contest stays closed to the student's teacher as well.
    if submission.contest is not None and not submission.contest.has_ended:
        return False
    return is_teacher(user) and ClassMember.objects.filter(
        student_id=submission.user_id, classroom__teacher=user,
        classroom__tasks__problem_id=submission.problem_id).exists()


def teacher_required(view):
    """404 rather than 403: students need not learn that the page exists."""
    @login_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not is_teacher(request.user):
            raise Http404
        return view(request, *args, **kwargs)
    return wrapper


def superuser_required(view):
    @login_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_superuser:
            raise Http404
        return view(request, *args, **kwargs)
    return wrapper


def navigation(request):
    """Template context: whether to show the Teacher menu."""
    user = getattr(request, "user", None)
    return {"is_teacher": bool(user) and is_teacher(user)}
