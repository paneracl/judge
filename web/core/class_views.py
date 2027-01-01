"""Classes: joining one, its task list, and the teacher's results table."""

from __future__ import annotations

import io
import secrets

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from . import listing
from .access import can_manage_class, is_admin, teacher_required
from .models import (ClassMember, Classroom, ClassTask, Problem, Submission, Tag)
from .teacher_views import _pk

# No 0/O, 1/I/L: codes are copied from a board by hand.
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def new_join_code() -> str:
    while True:
        code = "".join(secrets.choice(ALPHABET) for _i in range(6))
        if not Classroom.objects.filter(join_code=code).exists():
            return code


def _managed(request, pk) -> Classroom:
    classroom = get_object_or_404(Classroom.objects.select_related("teacher"), pk=pk)
    if not can_manage_class(request.user, classroom):
        raise Http404
    return classroom


# --- results --------------------------------------------------------------------

class Cell:
    """A student's best score on one task."""
    def __init__(self):
        self.score = None
        self.submission_id = None
        self.reached_at = None
        self.late = False
        self.full = False
        self.stale = False


def results(classroom, students=None):
    """(tasks, rows) for the results table; each row has .user .cells .total .solved"""
    tasks = list(classroom.tasks.select_related("problem"))
    if students is None:
        students = [m.student for m in classroom.members.select_related("student")]
    students = sorted(students, key=lambda u: (u.first_name or u.username).lower())
    cells = {(u.pk, t.problem_id): Cell() for u in students for t in tasks}
    # Oldest first, so the first submission to reach the best score is the one shown.
    found = (Submission.objects
             .filter(user__in=students, problem__in=[t.problem_id for t in tasks],
                     status=Submission.Status.DONE)
             .filter(Q(contest=None) | Q(contest__end_time__lte=timezone.now()))
             .order_by("created_at")
             .values_list("user_id", "problem_id", "pk", "score", "created_at", "judged_at"))
    due = {t.problem_id: t.due_at for t in tasks}
    changed = {t.problem_id: t.problem.tests_changed_at for t in tasks}
    for user_id, problem_id, pk, score, created, judged in found:
        cell = cells[user_id, problem_id]
        if cell.score is None or score > cell.score:
            cell.score, cell.submission_id, cell.reached_at = score, pk, created
            cell.late = bool(due[problem_id] and score > 0 and created > due[problem_id])
            cell.stale = bool(changed[problem_id] and judged and judged < changed[problem_id])
    rows = []
    for user in students:
        user.cells = [cells[user.pk, t.problem_id] for t in tasks]
        for cell, task in zip(user.cells, tasks):
            cell.full = cell.score is not None and cell.score >= task.problem.max_score
        user.total = sum(c.score or 0 for c in user.cells)
        user.solved = sum(c.full for c in user.cells)
        rows.append(user)
    for index, task in enumerate(tasks):
        task.solved_by = sum(r.cells[index].full for r in rows)
        task.stale = any(r.cells[index].stale for r in rows)
    return tasks, rows


# --- teacher --------------------------------------------------------------------

@teacher_required
def class_list(request):
    everyone = is_admin(request.user) and request.GET.get("all") == "1"
    if request.method == "POST":
        name = request.POST.get("name", "").strip()[:120]
        if name:
            classroom = Classroom.objects.create(name=name, teacher=request.user,
                                                 join_code=new_join_code())
            messages.success(request, _("Class created. Give the code to your students, "
                                        "then add tasks."))
            return redirect("class_manage", classroom.pk)
        messages.error(request, _("Give the class a name."))
    classes = Classroom.objects.select_related("teacher")
    if not everyone:
        classes = classes.filter(teacher=request.user)
    return render(request, "teach/class_list.html", {
        "everyone": everyone,
        "classes": classes.annotate(member_count=Count("members", distinct=True),
                                    task_count=Count("tasks", distinct=True))})


@teacher_required
def class_manage(request, pk):
    classroom = _managed(request, pk)
    tasks, rows = results(classroom)
    return render(request, "teach/class_manage.html", {
        "classroom": classroom, "tasks": tasks, "rows": rows})


@teacher_required
@require_POST
def class_action(request, pk):
    classroom = _managed(request, pk)
    action = request.POST.get("action")
    if action == "rename":
        name = request.POST.get("name", "").strip()[:120]
        if name:
            classroom.name = name
            classroom.save(update_fields=["name"])
    elif action == "toggle_join":
        classroom.join_open = not classroom.join_open
        classroom.save(update_fields=["join_open"])
    elif action == "new_code":
        classroom.join_code = new_join_code()
        classroom.join_open = True
        classroom.save(update_fields=["join_code", "join_open"])
        messages.success(request, _("New code: %(code)s. The old one no longer works.")
                         % {"code": classroom.join_code})
    elif action == "archive":
        classroom.is_archived = not classroom.is_archived
        classroom.join_open = not classroom.is_archived
        classroom.save(update_fields=["is_archived", "join_open"])
    elif action == "remove_student":
        member = classroom.members.filter(student_id=_pk(request.POST.get("id")))
        if member.delete()[0]:
            messages.success(request, _("The student was removed from the class. "
                                        "Their account and solutions stay."))
    return redirect("class_manage", classroom.pk)


class DueForm(forms.Form):
    due = forms.DateTimeField(required=False, input_formats=["%Y-%m-%dT%H:%M"])


@teacher_required
def class_tasks(request, pk):
    """Choose tasks from the library and set deadlines."""
    classroom = _managed(request, pk)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "add":
            added = 0
            for problem in Problem.objects.filter(
                    pk__in=[_pk(v) for v in request.POST.getlist("problem")]):
                # Public, or this teacher's own. Being able to open a private
                # task through someone else's class is not enough to share it.
                if problem.is_public or problem.owner_id == request.user.pk \
                        or is_admin(request.user):
                    added += ClassTask.objects.get_or_create(
                        classroom=classroom, problem=problem)[1]
            if added:
                messages.success(request, _("Tasks added: %(n)d.") % {"n": added})
            else:
                messages.error(request, _("Tick at least one task first."))
        elif action == "remove":
            classroom.tasks.filter(pk=_pk(request.POST.get("id"))).delete()
            messages.success(request, _("The task was removed from the class."))
        elif action == "due":
            form = DueForm(request.POST)
            if form.is_valid():
                classroom.tasks.filter(pk=_pk(request.POST.get("id"))).update(
                    due_at=form.cleaned_data["due"])
                messages.success(request, _("Deadline saved."))
            else:
                messages.error(request, _("That date was not understood."))
        return redirect(request.get_full_path())

    library = (Problem.objects.exclude(class_tasks__classroom=classroom)
               .filter(Q(is_public=True) | Q(owner=request.user), test_count__gt=0)
               .select_related("owner").prefetch_related("tags", "placements"))
    library, chapters = listing.by_chapter(library, request.GET)
    query = request.GET.get("q", "").strip()[:80]
    tag, level = request.GET.get("tag", ""), request.GET.get("level", "")
    library = listing.search(library, query)
    if tag:
        library = library.filter(tags__slug=tag)
    if level in Problem.Difficulty.values:
        library = library.filter(difficulty=level)
    if request.GET.get("mine"):
        library = library.filter(owner=request.user)
    return render(request, "teach/class_tasks.html", {
        "classroom": classroom,
        "tasks": classroom.tasks.select_related("problem"),
        "page": listing.page_of(request, library.distinct()),
        "tags": Tag.objects.filter(problems__isnull=False).distinct(),
        "levels": Problem.Difficulty.choices,
        "query": query, "tag": tag, "level": level, "mine": request.GET.get("mine"), **chapters,
    })


@teacher_required
def class_export(request, pk):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    classroom = _managed(request, pk)
    tasks, rows = results(classroom)
    book = Workbook()
    sheet = book.active
    sheet.title = "Results"

    def put(row, column, value):
        cell = sheet.cell(row=row, column=column, value=value)
        if isinstance(value, str):
            cell.data_type = "s"       # a name starting with "=" is not a formula
        return cell

    headings = [_("Full name"), _("Username"), *[t.problem.label for t in tasks],
                _("Solved"), _("Total")]
    for column, heading in enumerate(headings, 1):
        cell = put(1, column, heading)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    late = PatternFill("solid", fgColor="FFF2CC")
    any_late = False
    for number, row in enumerate(rows, 2):
        put(number, 1, row.first_name or row.username)
        put(number, 2, row.username)
        for column, cell in enumerate(row.cells, 3):
            target = put(number, column, cell.score)
            if cell.late:
                target.fill, any_late = late, True
        put(number, len(tasks) + 3, row.solved)
        put(number, len(tasks) + 4, row.total)
    if any_late:
        put(len(rows) + 3, 1, _("Yellow: reached after the deadline.")).fill = late
    for column in range(1, len(headings) + 1):
        sheet.column_dimensions[get_column_letter(column)].width = 26 if column == 1 else 16
    sheet.freeze_panes = "C2"

    data = io.BytesIO()
    book.save(data)
    response = HttpResponse(data.getvalue(), content_type=(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))
    response["Content-Disposition"] = f'attachment; filename="class-{classroom.pk}.xlsx"'
    return response


# --- student --------------------------------------------------------------------

class JoinForm(forms.Form):
    code = forms.CharField(max_length=20)
    full_name = forms.CharField(max_length=60, required=False)


@login_required
def my_classes(request):
    """A student's classes, and the box for a join code."""
    need_name = not request.user.first_name.strip()
    if request.method == "POST":
        code = "".join(c for c in request.POST.get("code", "").upper() if c.isalnum())
        name = request.POST.get("full_name", "").strip()[:60]
        classroom = Classroom.objects.filter(join_code=code, join_open=True,
                                             is_archived=False).first() if code else None
        if classroom is None:
            messages.error(request, _("That code doesn't match an open class. "
                                      "Check it with your teacher."))
        elif need_name and not name:
            messages.error(request, _("Write your full name, so that your teacher knows "
                                      "who you are."))
        else:
            try:
                with transaction.atomic():
                    if need_name:
                        User.objects.filter(pk=request.user.pk).update(first_name=name)
                    ClassMember.objects.create(classroom=classroom, student=request.user)
            except IntegrityError:
                pass                                # already a member
            messages.success(request, _("You are in the class %(name)s.")
                             % {"name": classroom.name})
            return redirect("class_detail", classroom.pk)
    classes = (Classroom.objects.filter(members__student=request.user)
               .select_related("teacher").annotate(task_count=Count("tasks", distinct=True)))
    return render(request, "core/class_list.html", {
        "classes": classes, "need_name": need_name,
        "code": request.POST.get("code", ""), "full_name": request.POST.get("full_name", "")})


@login_required
def class_detail(request, pk):
    classroom = get_object_or_404(Classroom.objects.select_related("teacher"), pk=pk)
    if not classroom.members.filter(student=request.user).exists():
        if can_manage_class(request.user, classroom):
            return redirect("class_manage", classroom.pk)
        raise Http404
    if request.method == "POST" and request.POST.get("action") == "leave":
        classroom.members.filter(student=request.user).delete()
        messages.success(request, _("You left the class."))
        return redirect("my_classes")
    tasks, rows = results(classroom, [request.user])
    now = timezone.now()
    for task, cell in zip(tasks, rows[0].cells):
        task.cell = cell
        task.overdue = bool(task.due_at and task.due_at < now)
    return render(request, "core/class_detail.html", {"classroom": classroom, "tasks": tasks})
