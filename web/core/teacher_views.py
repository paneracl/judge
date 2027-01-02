"""The Teacher menu: writing tasks, inviting teachers, and the guide."""

from __future__ import annotations

import hashlib
import secrets
import tempfile
from datetime import timedelta
from pathlib import Path

from django import forms
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import get_language, gettext as _, gettext_lazy
from django.views.decorators.http import require_POST

from . import authoring, curriculum, listing, pictures, solutions
from .access import (can_edit_problem, is_admin, is_teacher, superuser_required,
                     teacher_required)
from .forms import RegisterForm, SubmitForm
from .judging import enqueue
from .models import Problem, Statement, Submission, Teacher, TeacherInvite
from .packages import (MAX_MEMORY_MB, MAX_TESTS, MAX_TIME_LIMIT, PackageError, import_many,
                       import_package, loose_tests)
from .rendering import render_statement

INVITE_DAYS = 7
MAX_PDF_BYTES = 10 * 1024 * 1024


def own_problem(request, code) -> Problem:
    problem = get_object_or_404(Problem, code=code)
    if not can_edit_problem(request.user, problem):
        raise Http404
    return problem


# --- tasks --------------------------------------------------------------------

@teacher_required
def task_list(request):
    everyone = is_admin(request.user) and request.GET.get("all") == "1"
    tasks = Problem.objects.select_related("owner").prefetch_related("tags", "placements")
    if not everyone:
        tasks = tasks.filter(owner=request.user)
    query = request.GET.get("q", "").strip()[:80]
    tasks = (listing.search(tasks, query)
             .annotate(class_count=Count("class_tasks", distinct=True))
             .order_by("-created_at", "-pk"))
    return render(request, "teach/task_list.html", {
        "page": listing.page_of(request, tasks), "query": query, "everyone": everyone})


STATEMENT_TEMPLATE = {
    "el": "Περιγράψτε εδώ το πρόβλημα.\n\n## Είσοδος\n\nΜία γραμμή με έναν ακέραιο $n$ "
          "($1 \\le n \\le 1000$).\n\n## Έξοδος\n\nΈνας ακέραιος: …\n\n## Παράδειγμα\n\n"
          "| Είσοδος | Έξοδος |\n|---------|--------|\n| `5` | `25` |\n",
    "en": "Describe the problem here.\n\n## Input\n\nOne line with an integer $n$ "
          "($1 \\le n \\le 1000$).\n\n## Output\n\nOne integer: …\n\n## Example\n\n"
          "| Input | Output |\n|-------|--------|\n| `5` | `25` |\n",
}


def _is_greek(text: str) -> bool:
    return any("\u0370" <= c <= "\u03ff" or "\u1f00" <= c <= "\u1fff" for c in text)


class TaskForm(forms.ModelForm):
    """`title` is the box for the Greek title, `title_en` for the English one.

    The model stores the English (or only) title in `title` and the Greek one
    in `title_el`; see save().
    """
    title = forms.CharField(max_length=200, required=False, label=gettext_lazy("Title in Greek"))
    title_en = forms.CharField(max_length=200, required=False,
                               label=gettext_lazy("Title in English (optional)"))
    statement_el = forms.CharField(required=False, widget=forms.Textarea)
    statement_en = forms.CharField(required=False, widget=forms.Textarea)
    pdf_el = forms.FileField(required=False)
    pdf_en = forms.FileField(required=False)

    class Meta:
        model = Problem
        fields = ("tags", "difficulty", "time_limit", "memory_limit_mb")
        widgets = {"tags": forms.CheckboxSelectMultiple}
        labels = {"tags": gettext_lazy("Topics"),
                  "difficulty": gettext_lazy("Difficulty"),
                  "time_limit": gettext_lazy("Time limit (seconds)"),
                  "memory_limit_mb": gettext_lazy("Memory limit (MB)")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        task = self.instance
        if task.title_el:
            self.initial["title"] = task.title_el
            self.initial["title_en"] = task.title if task.title != task.title_el else ""
        elif task.title:
            self.initial["title" if _is_greek(task.title) else "title_en"] = task.title
        self.fields["tags"].label_from_instance = lambda tag: tag.label
        self.fields["difficulty"].choices = [("", "-"), *Problem.Difficulty.choices]
        for name, low, high in (("time_limit", 0.1, MAX_TIME_LIMIT),
                                ("memory_limit_mb", 16, MAX_MEMORY_MB)):
            # An administrator may have set a higher limit; don't block on it.
            high = max(high, getattr(self.instance, name) or 0)
            self.fields[name].min_value, self.fields[name].max_value = low, high
            self.fields[name].validators = [
                forms.fields.validators.MinValueValidator(low),
                forms.fields.validators.MaxValueValidator(high)]
            self.fields[name].widget.attrs.update(min=low, max=high, step="any")


    def clean_pdf_el(self):
        return self._pdf("pdf_el")

    def clean_pdf_en(self):
        return self._pdf("pdf_en")

    def _pdf(self, name):
        upload = self.cleaned_data[name]
        if upload:
            if upload.size > MAX_PDF_BYTES:
                raise forms.ValidationError(_("A PDF may be up to 10 MB."))
            if not upload.read(1024).lstrip().startswith(b"%PDF-"):
                raise forms.ValidationError(_("This is not a PDF file."))
            upload.seek(0)
        return upload

    def clean(self):
        data = super().clean()
        # With a PDF, the example text the editor opened with is not wanted.
        for language, example in STATEMENT_TEMPLATE.items():
            body = (data.get(f"statement_{language}") or "").replace("\r\n", "\n")
            if data.get(f"pdf_{language}") and body.strip() == example.strip():
                data[f"statement_{language}"] = ""
        if not data.get("title") and not data.get("title_en"):
            self.add_error("title", _("Write a title."))
        return data

    def save(self, commit=True):
        greek, english = self.cleaned_data["title"], self.cleaned_data["title_en"]
        self.instance.title = english or greek
        self.instance.title_el = greek
        return super().save(commit)


@teacher_required
def task_edit(request, code=None):
    problem = own_problem(request, code) if code else None
    initial = {}
    if problem is None:
        language = "el" if (get_language() or "").startswith("el") else "en"
        initial[f"statement_{language}"] = STATEMENT_TEMPLATE[language]
    else:
        for statement in problem.statements.all():
            initial[f"statement_{statement.language}"] = statement.body
    form = TaskForm(request.POST or None, request.FILES or None, instance=problem, initial=initial)
    uploads = request.FILES.getlist("pictures")
    if request.method == "POST" and form.is_valid():
        new = problem is None
        with transaction.atomic():
            task = form.save(commit=False)
            if new:
                task.code = authoring.make_code(task.title_el or task.title)
                task.owner = request.user
                task.test_count = 0
            task.save()
            form.save_m2m()
            task.set_places(_places_from(request.POST))
            for language in ("el", "en"):
                _save_statement(task, language, form.cleaned_data[f"statement_{language}"],
                                pdf=form.cleaned_data[f"pdf_{language}"],
                                drop_pdf=bool(request.POST.get(f"drop_pdf_{language}")))
            if "time_limit" in form.changed_data or "memory_limit_mb" in form.changed_data:
                if not new:
                    Problem.objects.filter(pk=task.pk).update(tests_changed_at=timezone.now())
            authoring.save_settings(task)
        pictures.remove(task, request.POST.getlist("drop_picture"))
        for error in pictures.save(task, uploads):
            messages.error(request, error)
        for name in sorted(_missing_pictures(task)):
            messages.warning(request, _("The text shows the picture %(name)s, but there is no "
                                        "such picture.") % {"name": name})
        if new:
            messages.success(request, _("Task created. Now add its tests."))
            return redirect("task_tests", task.code)
        messages.success(request, _("Saved."))
        return redirect("task_home", task.code)
    if uploads:
        # A browser never sends a file twice by itself.
        messages.warning(request, _("Nothing was saved yet. Correct the error below and add "
                                    "the pictures again."))
    return render(request, "teach/task_edit.html", {
        "form": form, "task": problem,
        "grades": curriculum.choices(),
        "places": _place_rows(_places_from(request.POST) if request.method == "POST"
                              else problem.places if problem else []),
        "pictures": pictures.names(problem) if problem else [],
        "pdfs": {s.language: True for s in problem.statements.all() if s.has_pdf}
        if problem else {}})


def _places_from(data) -> list[str]:
    """The rows of class and chapter dropdowns. A chapter of another class than
    the one beside it (possible only without JavaScript) is left out."""
    places = []
    for grade, chapter in zip(data.getlist("grade"), data.getlist("chapter")):
        found = curriculum.parse(chapter or grade)
        if grade and found:
            places.append(chapter if chapter and found[0] == grade else grade)
    return [p for p in places if curriculum.parse(p)]


def _place_rows(places) -> list[tuple[str, str]]:
    """(class, place) for each row of dropdowns; always at least one row."""
    return [(p.partition(":")[0], p) for p in places] or [("", "")]


def _missing_pictures(task) -> set[str]:
    used = set()
    for statement in task.statements.all():
        used |= pictures.used_in(render_statement(statement.body, statement.body_format))
    return used - set(pictures.names(task))


def _save_statement(problem, language, body, *, pdf=None, drop_pdf=False) -> None:
    body = body.replace("\r\n", "\n").strip()
    existing = problem.statements.filter(language=language).first()
    if existing is not None and existing.pdf and (pdf or drop_pdf):
        existing.pdf.delete()
    if pdf:
        if existing is None:
            existing = Statement(problem=problem, language=language,
                                 is_default=not problem.statements.exists())
        existing.pdf.save(f"{language}.pdf", pdf, save=True)
    if existing is None:
        if body:
            first = not problem.statements.exists()
            Statement.objects.create(problem=problem, language=language, body=body,
                                     is_default=first)
    elif body or existing.pdf:
        if existing.body.strip() != body:
            existing.body = body
            existing.save(update_fields=["body", "updated_at"])
    else:
        existing.delete()


@teacher_required
def task_home(request, code):
    task = own_problem(request, code)
    solutions.refresh(task, task.owner, request.user)
    outdated = 0
    if task.tests_changed_at:
        outdated = task.submissions.filter(
            contest=None, status=Submission.Status.DONE,
            judged_at__lt=task.tests_changed_at).exclude(pk=task.model_solution_id).count()
    return render(request, "teach/task_home.html", {
        "task": task,
        "has_statement": _has_statement(task),
        "model": solutions.summary(task),
        "languages": SubmitForm().fields["language"].choices,
        "outdated": outdated,
        "for_nothing": authoring.points_for_nothing(task),
        "submission_count": task.submissions.count(),
        "used_in": task.class_tasks.select_related("classroom__teacher"),
        "can_delete": _can_delete(task),
    })


def _has_statement(task) -> bool:
    return any(s.has_body or s.has_pdf for s in task.statements.all())


def _can_delete(task) -> bool:
    return not (task.submissions.exclude(user=task.owner).exclude(pk=task.model_solution_id).exists()
                or task.class_tasks.exists() or task.contest_problems.exists())


@teacher_required
@require_POST
def task_action(request, code):
    task = own_problem(request, code)
    action = request.POST.get("action")
    if action == "publish":
        if not (_has_statement(task) and task.test_count):
            messages.error(request, _("Write a statement and add at least one test first."))
        else:
            Problem.objects.filter(pk=task.pk).update(is_public=True)
            messages.success(request, _("The task is now public."))
            if solutions.summary(task)["state"] != "good":
                messages.warning(request, _("No solution has passed all its tests yet, so a test "
                                            "may be wrong. Add a model solution below."))
    elif action == "solution":
        form = SubmitForm(request.POST, request.FILES)
        if form.is_valid():
            data = form.cleaned_data
            solutions.use(task, request.user, data["language"], data["source"],
                          data.get("source_name", ""))
            messages.success(request, _("The solution is being run on every test."))
        else:
            for errors in form.errors.values():
                for error in errors:
                    messages.error(request, error)
    elif action == "unpublish":
        Problem.objects.filter(pk=task.pk).update(is_public=False)
        messages.success(request, _("The task is now private. Classes that use it keep it."))
    elif action == "regrade":
        # Contest results are left alone: changing those is an administrator's call.
        count = 0
        for submission in task.submissions.filter(contest=None, status=Submission.Status.DONE):
            submission.status = Submission.Status.PENDING
            submission.claimed_at = None
            submission.save(update_fields=["status", "claimed_at"])
            enqueue(submission)
            count += 1
        messages.success(request, _("%(n)d submissions are being graded again.") % {"n": count})
    elif action == "delete":
        if not _can_delete(task):
            messages.error(request, _("Students have already used this task, so it can't be "
                                      "deleted. Make it private instead."))
        else:
            import shutil
            folder = task.package_dir
            task.delete()
            shutil.rmtree(folder, ignore_errors=True)
            messages.success(request, _("The task was deleted."))
            return redirect("task_list")
    return redirect("task_home", task.code)


@teacher_required
def task_tests(request, code):
    task = own_problem(request, code)
    simple = authoring.is_simple(authoring.read_spec(task))
    groups, errors = None, []
    if request.method == "POST" and request.FILES.get("archive"):
        try:
            _import_tests(request, task)
        except PackageError as exc:
            errors.append(_("The file was not accepted: %(why)s") % {"why": exc})
        else:
            messages.success(request, _("Tests saved."))
            return redirect("task_home", task.code)
    elif request.method == "POST" and simple:
        groups, errors = _groups_from(request.POST)
        if not errors:
            try:
                warnings = authoring.save_groups(task, groups)
            except PackageError as exc:
                errors.append(str(exc))
            else:
                for warning in warnings:
                    if "points total" not in warning:
                        messages.warning(request, warning)
                total = sum(g.points for g in groups)
                if abs(total - 100) > 1e-6:
                    messages.warning(request, _("The groups add up to %(n)g points, not 100.")
                                     % {"n": total})
                blank = sum(not t.size and not t.output.strip() for g in groups for t in g.tests)
                if blank:
                    messages.warning(request, _(
                        "Tests with no expected output: %(n)d. In those the program must print "
                        "nothing. If you left one empty by mistake, fill it in.") % {"n": blank})
                messages.success(request, _("Tests saved."))
                return redirect("task_home", task.code)
    if groups is None and simple:
        groups = authoring.load_groups(task)
        if not any(g.tests for g in groups):
            groups[0].tests.append(authoring.EditTest())
    return render(request, "teach/task_tests.html", {
        "task": task, "groups": groups, "simple": simple, "errors": errors})


def _groups_from(data) -> tuple[list, list[str]]:
    """Groups and tests from the posted form. Parallel lists, one item each."""
    groups, errors = [], []
    for points, aggregation in zip(data.getlist("g_points"), data.getlist("g_mode")):
        try:
            value = float(points.replace(",", "."))
            if not 0 <= value <= 1000:
                raise ValueError
        except ValueError:
            errors.append(_("Points must be a number from 0 to 1000."))
            value = 0.0
        groups.append(authoring.Group(
            value, aggregation if aggregation in ("min", "sum") else "min"))
    columns = [data.getlist(k) for k in ("t_group", "t_keep", "t_size", "t_input", "t_output")]
    for group, keep, size, text_in, text_out in zip(*columns):
        try:
            target = groups[int(group)]
            size = int(size or 0)
            if int(group) < 0 or size < 0:
                raise ValueError
        except (ValueError, IndexError):
            errors.append(_("The form was incomplete. Please try again."))
            return groups or [authoring.Group()], errors
        # The name is used as a file name, so only one that exists will do;
        # save_groups checks that. Here, refuse anything that isn't a plain name.
        if size and ("/" in keep or "\\" in keep or keep.startswith(".")):
            raise Http404
        if not size and not text_in.strip() and not text_out.strip():
            continue                                # an empty row
        target.tests.append(authoring.EditTest(keep, text_in, text_out, size))
    groups = [g for g in groups if g.tests] or [authoring.Group(tests=[authoring.EditTest()])]
    tests = [t for g in groups for t in g.tests]
    if not any(t.size or t.input.strip() or t.output.strip() for t in tests):
        errors.append(_("Add at least one test."))
    elif not any(t.size or t.output.strip() for t in tests):
        errors.append(_("At least one test must have an expected output."))
    if sum(len(g.tests) for g in groups) > MAX_TESTS:
        errors.append(_("At most %(n)d tests are allowed.") % {"n": MAX_TESTS})
    return groups, list(dict.fromkeys(errors))


def _import_upload(request, *, code=None, replace=False):
    """Import the uploaded zip. Raises PackageError, whatever goes wrong."""
    import zipfile
    with tempfile.NamedTemporaryFile(suffix=".zip") as tmp:
        for chunk in request.FILES["archive"].chunks():
            tmp.write(chunk)
        tmp.flush()
        try:
            problem, warnings, _notes = import_package(
                Path(tmp.name), code=code, replace=replace, owner=request.user,
                limited=not is_admin(request.user))
        except zipfile.BadZipFile:
            raise PackageError(_("this is not a zip file.")) from None
        except (ValueError, TypeError, AttributeError, KeyError, OSError) as exc:
            raise PackageError(f"{type(exc).__name__}: {exc}") from exc
        solutions.use_from_package(problem, request.user, problem.package_dir)
    for warning in warnings:
        messages.warning(request, warning)
    return problem


def _import_tests(request, task) -> None:
    """A zip for the tests page: a whole package, or only test files."""
    import zipfile
    with tempfile.NamedTemporaryFile(suffix=".zip") as tmp:
        for chunk in request.FILES["archive"].chunks():
            tmp.write(chunk)
        tmp.flush()
        try:
            pairs = loose_tests(Path(tmp.name))
        except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError):
            raise PackageError(_("this is not a zip file.")) from None
    request.FILES["archive"].seek(0)
    if pairs is None:
        _import_upload(request, code=task.code, replace=True)
        return
    for warning in authoring.replace_tests(task, pairs):
        messages.warning(request, warning)
    messages.info(request, _("The zip held %(n)d tests. They are in one group of 100 points, "
                             "and the first one is the example.") % {"n": len(pairs)})


@superuser_required
def bulk_upload(request):
    """Many packages in one zip, for moving an archive of problems here."""
    import zipfile
    report = None
    if request.method == "POST" and request.FILES.get("archive"):
        with tempfile.NamedTemporaryFile(suffix=".zip") as tmp:
            for chunk in request.FILES["archive"].chunks():
                tmp.write(chunk)
            tmp.flush()
            try:
                report = import_many(Path(tmp.name), request.user)
            except (zipfile.BadZipFile, PackageError, OSError) as exc:
                why = exc if isinstance(exc, PackageError) else _("this is not a zip file.")
                messages.error(request, _("The file was not accepted: %(why)s") % {"why": why})
    counts = {status: sum(e["status"] == status for e in report or ())
              for status in ("added", "skipped", "failed")}
    return render(request, "teach/bulk_upload.html", {"report": report, "counts": counts})


@teacher_required
def task_upload(request):
    if request.method == "POST" and request.FILES.get("archive"):
        try:
            problem = _import_upload(request, code=request.POST.get("code", "").strip() or None)
        except PackageError as exc:
            messages.error(request, _("The file was not accepted: %(why)s") % {"why": exc})
        else:
            messages.success(request, _("Task created."))
            return redirect("task_home", problem.code)
    return render(request, "teach/task_upload.html")


@teacher_required
@require_POST
def preview(request):
    problem = Problem.objects.filter(code=request.GET.get("code", "")).first()
    known = problem is not None and can_edit_problem(request.user, problem)
    return JsonResponse({"html": render_statement(request.POST.get("body", "")[:200_000],
                                                  request.POST.get("format", "md"),
                                                  problem.pictures_url if known else "")})


def guide(request):
    greek = (get_language() or "").startswith("el")
    return render(request, f"teach/guide_{'el' if greek else 'en'}.html")


# --- teachers and invitations ---------------------------------------------------

def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class InviteForm(forms.ModelForm):
    class Meta:
        model = TeacherInvite
        fields = ("name", "school")
        labels = {"name": gettext_lazy("Full name"), "school": gettext_lazy("School")}


@superuser_required
def people(request):
    """Invite teachers, and turn a teacher back into an ordinary account."""
    link, invited = None, None
    form = InviteForm(request.POST if request.POST.get("action") == "invite" else None)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "invite" and form.is_valid():
            token = secrets.token_urlsafe(24)
            invited = form.save(commit=False)
            invited.token_hash = _hash(token)
            invited.expires_at = timezone.now() + timedelta(days=INVITE_DAYS)
            invited.save()
            # Shown once, on this page only: the database keeps just the hash.
            link = request.build_absolute_uri(reverse("teacher_invite", args=[token]))
            form = InviteForm()
        elif action == "cancel":
            TeacherInvite.objects.filter(pk=_pk(request.POST.get("id"))).delete()
            messages.success(request, _("The invitation was cancelled."))
            return redirect("teacher_people")
        elif action == "demote":
            teacher = get_object_or_404(Teacher, pk=_pk(request.POST.get("id")))
            teacher.delete()
            messages.success(request, _("%(name)s is no longer a teacher.")
                             % {"name": teacher.user.username})
            return redirect("teacher_people")
    teachers = (User.objects.filter(Q(teacher__isnull=False) | Q(is_staff=True))
                .select_related("teacher")
                .annotate(task_count=Count("owned_problems", distinct=True),
                          class_count=Count("classrooms", distinct=True))
                .order_by("username"))
    return render(request, "teach/people.html", {
        "form": form, "link": link, "invited": invited, "teachers": teachers,
        "invites": TeacherInvite.objects.all(), "days": INVITE_DAYS})


def _pk(value) -> int:
    return int(value) if value and value.isascii() and value.isdigit() and len(value) < 12 else 0


def accept_invite(request, token):
    """Open to anyone holding the link. Nothing happens until the form is sent,
    so a mail scanner that opens links cannot use one up."""
    invite = TeacherInvite.objects.filter(token_hash=_hash(token)).first()
    if invite is None or invite.is_expired:
        return render(request, "teach/invite.html", {"invite": None}, status=404)
    if is_teacher(request.user):
        messages.info(request, _("You are already a teacher. Sign out first if the "
                                 "invitation is for someone else."))
        return redirect("task_list")

    signed_in = request.user.is_authenticated
    form = None
    if not signed_in:
        form = RegisterForm(request.POST or None, initial={"first_name": invite.name})
    if request.method == "POST" and (signed_in or form.is_valid()):
        with transaction.atomic():
            # Two people opening the same link at once: only one delete succeeds.
            deleted, _rows = TeacherInvite.objects.filter(pk=invite.pk).delete()
            if not deleted:
                return redirect(request.path)
            user = request.user if signed_in else form.save()
            if not user.first_name:
                user.first_name = invite.name
                user.save(update_fields=["first_name"])
            Teacher.objects.create(user=user, school=invite.school)
        if not signed_in:
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(request, _("Welcome. You now have a teacher account."))
        return redirect("teacher_guide")
    return render(request, "teach/invite.html", {"invite": invite, "form": form})
