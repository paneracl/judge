from __future__ import annotations

import re
from datetime import timedelta

from axes.utils import reset as axes_reset
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Max, Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _

from . import statements as statements_module
from . import listing, pictures
from .access import can_edit_problem, can_view_problem, can_view_statement
import json

from .forms import LANGUAGE_TEMPLATES, RegisterForm, SubmitForm, submit_form_for
from .judging import enqueue, enqueue_run
from .models import (VERDICT_ADVICE, Contest, Draft, Problem, RunEvent, RunJob,
                     Submission, Tag)

from judge import Problem as JudgeProblem, languages


def problem_list(request):
    problems = Problem.objects.prefetch_related("tags", "placements")
    if not request.user.is_staff:
        problems = problems.filter(is_public=True)
    problems, chapters = listing.by_chapter(problems, request.GET)

    # Only offer tags that at least one visible problem carries.
    all_tags = Tag.objects.filter(problems__in=problems).distinct()
    active_tag = None
    if request.GET.get("tag"):
        active_tag = get_object_or_404(Tag, slug=request.GET["tag"])
        problems = problems.filter(tags=active_tag)
    level = request.GET.get("level", "")
    if level in Problem.Difficulty.values:
        problems = problems.filter(difficulty=level)
    query = request.GET.get("q", "").strip()[:80]
    problems = listing.search(problems, query)

    best: dict[int, float] = {}
    if request.user.is_authenticated:
        rows = (Submission.objects
                .filter(user=request.user, status=Submission.Status.DONE)
                # "Verdict only" contests keep scores back; don't leak them here.
                .exclude(Q(contest__feedback=Contest.Feedback.MINIMAL)
                         & (Q(contest__end_time__gt=timezone.now())
                            | Q(contest__reveal_after_end=False)))
                .values("problem_id")
                .annotate(best=Max("score")))
        best = {row["problem_id"]: row["best"] for row in rows}

    page = listing.page_of(request, problems)
    for problem in page:
        problem.best = best.get(problem.pk)

    return render(request, "core/problem_list.html", {
        "page": page, "all_tags": all_tags, "active_tag": active_tag,
        "query": query, "level": level, "levels": Problem.Difficulty.choices,
        **chapters,
    })


def problem_detail(request, code):
    problem = get_object_or_404(Problem, code=code)
    if not can_view_problem(request.user, problem):
        raise Http404
    form, editing = submit_form_for(request, problem)
    return _problem_page(request, problem, form, editing)


def with_score_visibility(submissions, user) -> list:
    """Mark which rows may show their score, for tables of submissions."""
    rows = list(submissions)
    for row in rows:
        row.show_score = row.score_visible_to(user)
    return rows


def _problem_page(request, problem, form, editing=None):
    """The problem page around a given form, so that a refused submission
    comes back with the student's code still in the editor."""
    recent = []
    if request.user.is_authenticated:
        recent = with_score_visibility(
            problem.submissions.filter(user=request.user)
            .select_related("contest")[:10], request.user)
    statement, all_statements = statements_module.pick(problem, request)
    return render(request, "core/problem_detail.html", {
        "problem": problem,
        "can_edit": can_edit_problem(request.user, problem),
        "recent": recent,
        "form": form,
        "editing": editing,
        "statement": statement,
        "all_statements": all_statements,
        "language_templates_json": json.dumps(LANGUAGE_TEMPLATES),
        "sample_input": _sample_input_for(problem),
    })


def problem_statement_pdf(request, code, language):
    """Public-problem PDF. Contest problems go through the contest view."""
    problem = get_object_or_404(Problem, code=code)
    if not can_view_problem(request.user, problem):
        raise Http404
    return statements_module.serve_pdf(problem, language, request)


def problem_image(request, code, name):
    """A picture of the statement, for whoever may read the statement."""
    problem = get_object_or_404(Problem, code=code)
    path = pictures.folder(problem) / name
    if not pictures.NAME_RE.fullmatch(name) or not path.is_file() \
            or not can_view_statement(request.user, problem):
        raise Http404
    response = FileResponse(path.open("rb"),
                            content_type=pictures.TYPES[name.rsplit(".", 1)[1]])
    response["Cache-Control"] = "private, max-age=300"
    return response


@login_required
def submit(request, code):
    problem = get_object_or_404(Problem, code=code)
    if not can_view_problem(request.user, problem):
        raise Http404

    if request.method != "POST":
        # A refused submission is shown at this address, so links like ?lang=el
        # on that page land here. Pass them on.
        return redirect(f"{problem.get_absolute_url()}?{request.GET.urlencode()}".rstrip("?"))

    form = SubmitForm(request.POST, request.FILES)
    if not form.is_valid():
        return _problem_page(request, problem, form)

    cooldown = settings.SUBMIT_COOLDOWN_SECONDS
    if cooldown and not request.user.is_staff:
        since = timezone.now() - timedelta(seconds=cooldown)
        if Submission.objects.filter(user=request.user, created_at__gte=since).exists():
            messages.error(request,
                           _("Please wait %(n)d seconds between submissions.") % {"n": cooldown})
            return _problem_page(request, problem, form)

    cap = settings.SUBMIT_HOURLY_CAP
    if cap and not request.user.is_staff:
        hour_ago = timezone.now() - timedelta(hours=1)
        if Submission.objects.filter(user=request.user,
                                     created_at__gte=hour_ago).count() >= cap:
            messages.error(request,
                           _("You've reached the limit of %(n)d submissions per hour. "
                             "Take a moment, then try again.") % {"n": cap})
            return _problem_page(request, problem, form)

    if not (problem.package_exists and problem.test_count):
        messages.error(request, _("This problem has no test data installed yet."))
        return _problem_page(request, problem, form)

    submission = Submission.objects.create(
        user=request.user,
        problem=problem,
        language=form.cleaned_data["language"],
        source=form.cleaned_data["source"],
        source_name=form.cleaned_data.get("source_name", ""),
        feedback_mode="full",
    )
    Draft.objects.filter(user=request.user, problem=submission.problem).delete()
    enqueue(submission)
    return redirect(submission)


@login_required
def save_draft(request, code):
    problem = get_object_or_404(Problem, code=code)
    if not can_view_problem(request.user, problem):
        raise Http404
    return _save_draft_for(request, problem)


def _save_draft_for(request, problem):
    """Keep what is in the editor. The caller has already decided access."""
    if request.method != "POST":
        return JsonResponse({"error": "POST required"}, status=405)
    language = request.POST.get("language", "")
    source = (request.POST.get("source") or "").replace("\r\n", "\n").replace("\0", "")
    if language not in languages.LANGUAGES \
            or len(source.encode("utf-8")) > settings.MAX_SOURCE_BYTES:
        return JsonResponse({"saved": False}, status=400)
    mine = Draft.objects.filter(user=request.user, problem=problem)
    # Nothing worth keeping: an empty box, an untouched skeleton, or the code
    # just submitted (a save that was still on its way when they pressed Submit).
    code = source.strip()
    latest = (problem.submissions.filter(user=request.user)
              .order_by("-created_at").values_list("source", flat=True).first())
    if not code or code == (latest or "").strip() \
            or code in {t.strip() for t in LANGUAGE_TEMPLATES.values()}:
        mine.delete()
        return JsonResponse({"saved": False})
    Draft.objects.update_or_create(user=request.user, problem=problem,
                                   defaults={"language": language, "source": source})
    return JsonResponse({"saved": True})


def _student_message(test, sample_test) -> str:
    """What a student may read about one test.

    A checker's message quotes the expected answer, and the student's own
    output next to it, which a program can use to print the hidden input. With
    either, a task can be solved by copying answers test by test. So outside
    the sample test only the place of the first difference is shown. Messages
    about crashes and limits say nothing about the test and stay.
    """
    if test.name == sample_test or test.verdict not in ("AC", "PA", "WA", "IE"):
        return test.message
    if test.verdict == "IE":
        return _("Judge error; this is not your fault")
    if test.verdict != "WA":
        return ""
    if match := re.match(r"token (\d+):", test.message):
        return _("First difference at value %(n)s of your output") % {"n": match[1]}
    if re.match(r"expected \d+ tokens, got", test.message):
        return _("Your output has too many or too few values")
    return ""


def _advice(submission, subtasks) -> str:
    """One hint about the verdict, from what this viewer can already see.

    "Partial" says only that some tests failed. When the first failed test on
    the page timed out or crashed, that is the more useful thing to talk about.
    """
    verdict = submission.verdict
    if verdict == "PA":
        failed = [test.verdict for subtask in subtasks for test in subtask.visible_tests
                  if test.verdict not in ("AC", "SK")]
        if failed and failed[0] in VERDICT_ADVICE:
            verdict = failed[0]
    return VERDICT_ADVICE.get(verdict, "")


def _sample_test_for(problem) -> str | None:
    if not problem.package_exists:
        return None
    try:
        return JudgeProblem(problem.package_dir).sample_test()
    except Exception:                              # noqa: BLE001 - never break the page
        return None


@login_required
def submission_detail(request, pk):
    submission = get_object_or_404(
        Submission.objects.select_related("problem", "user", "contest"), pk=pk)
    if not submission.visible_to(request.user):
        raise Http404

    subtasks = list(submission.subtask_results.prefetch_related("test_results"))
    for subtask in subtasks:
        fraction = (subtask.awarded / subtask.points) if subtask.points else 0.0
        subtask.fill_pct = round(fraction * 100, 2)
        subtask.state = "full" if fraction >= 0.999 else ("zero" if fraction <= 0.001
                                                          else "partial")

    # Judging always stored full detail; how much of it this viewer may see is
    # decided here, so a contest can reveal everything after it finishes
    # without rejudging anything.
    level = "full"
    if submission.contest is not None:
        level = submission.contest.detail_level_for(request.user)

    for subtask in subtasks:
        tests = list(subtask.test_results.all())
        if level == "full":
            subtask.visible_tests = tests
        elif level == "subtask":
            subtask.visible_tests = []
        elif level == "first":
            shown = []
            for test in tests:
                shown.append(test)
                if test.verdict != "AC":
                    break
            subtask.visible_tests = shown
        else:
            subtask.visible_tests = []

    message = submission.message
    if not can_edit_problem(request.user, submission.problem):
        sample_test = _sample_test_for(submission.problem)
        for subtask in subtasks:
            for test in subtask.visible_tests:
                test.message = _student_message(test, sample_test)
        if message:                                # an exception from the judge
            message = _("The judge could not grade this submission. It is not your "
                        "fault; please tell your teacher.")

    return render(request, "core/submission_detail.html", {
        "submission": submission,
        "advice": _advice(submission, subtasks),
        "message": message,
        "subtasks": [] if level == "minimal" else subtasks,
        "detail_level": level,
        "hide_score": not submission.score_visible_to(request.user),
        "edit_url": submission.edit_url_for(request.user),
    })


@login_required
def submission_status(request, pk):
    """Small JSON endpoint so the result page can refresh itself while queued."""
    submission = get_object_or_404(Submission, pk=pk)
    if not submission.visible_to(request.user):
        raise Http404
    show = submission.score_visible_to(request.user)
    return JsonResponse({
        "status": submission.status,
        "verdict": submission.verdict,
        "score": submission.score if show else None,
        "max_score": submission.max_score,
    })


def _sample_input_for(problem):
    """Sample input to prefill Run Code, or "" if none can be safely shown.

    Respects the same hide_sample_input opt-out as the runner, so a problem
    with a secret first test never puts that input into the page.
    """
    if not problem.package_exists:
        return ""
    try:
        sample = JudgeProblem(problem.package_dir).sample_input()
    except Exception:                              # noqa: BLE001 - never break the page
        return ""
    return sample or ""


@login_required
def run_code(request, code):
    """Compile + run on custom input, ungraded (HackerRank-style "Run Code").

    Runs untrusted code on demand, so it enforces its own rate limits and
    never counts toward the submission cap. The run itself uses the same
    sandbox and limits as judging.
    """
    problem = get_object_or_404(Problem, code=code)
    if not can_view_problem(request.user, problem):
        raise Http404
    return _run_code_for(request, problem)


def _run_code_for(request, problem):
    """Shared Run Code implementation. The caller has already decided access."""
    if request.method != "POST":
        return JsonResponse({"status": "error", "message": "POST required"}, status=405)
    if not problem.package_exists:
        return JsonResponse({"status": "error",
                             "message": _("This problem has no test data installed.")})

    language = request.POST.get("language", languages.DEFAULT_LANGUAGE)
    if language not in languages.LANGUAGES:
        return JsonResponse({"status": "error", "message": _("Unknown language.")})

    source = (request.POST.get("source") or "").replace("\r\n", "\n").replace("\0", "")
    if not source.strip():
        return JsonResponse({"status": "error", "message": _("There's no code to run.")})
    if len(source.encode("utf-8")) > settings.MAX_SOURCE_BYTES:
        return JsonResponse({"status": "error", "message": _("Your code is too large.")})

    stdin_text = (request.POST.get("stdin") or "").replace("\r\n", "\n").replace("\0", "")
    # Empty box -> run against the problem's sample input, so a student who
    # just hits Run sees a meaningful result instead of feeding the program
    # nothing. The student can always type their own input to override.
    if not stdin_text.strip():
        judge_problem_for_sample = JudgeProblem(problem.package_dir)
        sample = judge_problem_for_sample.sample_input()
        if sample:
            stdin_text = sample.replace("\r\n", "\n")
    if len(stdin_text.encode("utf-8")) > settings.MAX_RUN_INPUT_BYTES:
        limit_kb = settings.MAX_RUN_INPUT_BYTES // 1024
        return JsonResponse({"status": "error",
                             "message": _("Your input is too large (limit %(kb)d KB).") % {"kb": limit_kb}})

    # --- rate limiting (staff exempt) ------------------------------------
    if not request.user.is_staff:
        now = timezone.now()
        minute_ago = now - timedelta(minutes=1)
        hour_ago = now - timedelta(hours=1)
        recent = RunEvent.objects.filter(user=request.user, created_at__gte=hour_ago)
        hourly = recent.count()
        if hourly >= settings.RUN_HOURLY_CAP:
            return JsonResponse({"status": "rate_limited",
                                 "message": _("You've reached the hourly Run limit. "
                                              "Submit your solution, or try again later.")})
        per_minute = recent.filter(created_at__gte=minute_ago).count()
        if per_minute >= settings.RUN_PER_MINUTE:
            return JsonResponse({"status": "rate_limited",
                                 "message": _("You're running very frequently — "
                                              "wait a few seconds and try again.")})

    RunEvent.objects.create(user=request.user)
    if not request.user.is_staff:
        RunEvent.objects.filter(
            user=request.user,
            created_at__lt=timezone.now() - timedelta(hours=2)).delete()

    # The run itself happens in a judge worker, never in the web process.
    job = RunJob.objects.create(user=request.user, problem=problem,
                                language=language, source=source, stdin=stdin_text)
    enqueue_run(job)
    return _run_job_response(request, job)


def _run_job_response(request, job):
    if job.status == RunJob.Status.DONE and job.result is not None:
        return JsonResponse(job.result)
    return JsonResponse({"status": "queued",
                         "poll_url": reverse("run_status", args=[job.pk])})


@login_required
def run_status(request, pk):
    """Poll endpoint for a queued Run Code request. Owner only."""
    job = get_object_or_404(RunJob, pk=pk, user=request.user)
    return _run_job_response(request, job)


@login_required
def submission_list(request):
    queryset = Submission.objects.select_related("problem", "user", "contest")
    if not request.user.is_staff:
        queryset = queryset.filter(user=request.user)
    page = Paginator(queryset, 50).get_page(request.GET.get("page"))
    page.object_list = with_score_visibility(page.object_list, request.user)
    return render(request, "core/submission_list.html", {"page": page})


class ChangePasswordView(auth_views.PasswordChangeView):
    # Own template name: the admin ships one called password_change_form.html,
    # and whichever app is found first would win for both.
    template_name = "registration/change_password.html"
    success_url = reverse_lazy("problem_list")

    def form_valid(self, form):
        messages.success(self.request, _("Your password has been changed."))
        return super().form_valid(form)


class SetPasswordView(auth_views.PasswordResetConfirmView):
    """Opened from the one-time link a teacher creates in the admin."""
    template_name = "registration/set_password.html"
    success_url = reverse_lazy("login")

    def form_valid(self, form):
        # Whoever forgot a password has usually also locked themselves out.
        axes_reset(username=self.user.get_username())
        messages.success(self.request, _("Your new password is set. Sign in with it."))
        return super().form_valid(form)


def register(request):
    # Where they were going when they found out they need an account.
    target = request.POST.get("next") or request.GET.get("next") or ""
    if not url_has_allowed_host_and_scheme(target, {request.get_host()},
                                           require_https=request.is_secure()):
        target = ""
    if request.user.is_authenticated:
        return redirect(target or "problem_list")
    form = RegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        # Two backends are configured (axes + ModelBackend), so Django needs
        # to be told which one vouches for a user who never typed a password
        # into the login form; without this, every sign-up is a 500.
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(request, _("Welcome. Your account is ready."))
        return redirect(target or "problem_list")
    return render(request, "registration/register.html", {"form": form, "next": target})
