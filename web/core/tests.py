"""
Scoreboard tests.

These check arithmetic, not rendering. Penalty maths is exactly the kind of
thing that looks right, ships, and is discovered to be wrong by a student who
came second.

    python3 manage.py test core
"""

from io import StringIO
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from core import scoreboard
from core.models import (Contest, ContestProblem, Participation, Problem,
                         Submission)


class ScoreboardTests(TestCase):
    def setUp(self):
        self.start = timezone.now() - timedelta(hours=3)
        self.end = self.start + timedelta(hours=5)      # still running
        self.alice = User.objects.create_user("alice")
        self.bob = User.objects.create_user("bob")
        self.problems = [
            Problem.objects.create(code=f"p{i}", title=f"Problem {i}",
                                   max_score=100, is_public=True)
            for i in (1, 2)
        ]

    def make_contest(self, scoring, **kwargs):
        contest = Contest.objects.create(
            name="Test", slug=f"t-{scoring}-{kwargs.get('freeze_minutes', 0)}",
            start_time=self.start, end_time=self.end,
            scoring=scoring, penalty_minutes=20, **kwargs)
        for index, problem in enumerate(self.problems):
            ContestProblem.objects.create(contest=contest, problem=problem,
                                          label="AB"[index], order=index)
        for user in (self.alice, self.bob):
            Participation.objects.create(contest=contest, user=user)
        return contest

    def submit(self, contest, user, problem, verdict, minutes, score=None):
        if score is None:
            score = 100.0 if verdict == "AC" else 0.0
        submission = Submission.objects.create(
            user=user, problem=problem, contest=contest, counts_for_ranking=True,
            language="cpp17", source="x", status=Submission.Status.DONE,
            verdict=verdict, score=score, max_score=100.0)
        Submission.objects.filter(pk=submission.pk).update(
            created_at=self.start + timedelta(minutes=minutes))
        return submission

    # --- ICPC ----------------------------------------------------------

    def test_icpc_penalty_counts_only_rejects_before_the_accept(self):
        contest = self.make_contest(Contest.Scoring.ICPC)
        # alice: two wrong, then accepted at minute 45 -> 45 + 2*20 = 85
        self.submit(contest, self.alice, self.problems[0], "WA", 10)
        self.submit(contest, self.alice, self.problems[0], "TLE", 20)
        self.submit(contest, self.alice, self.problems[0], "AC", 45)
        # a later submission on a solved problem must not add penalty
        self.submit(contest, self.alice, self.problems[0], "WA", 60)

        board = scoreboard.build(contest, viewer=self.alice)
        row = next(r for r in board["rows"] if r.user == self.alice)
        self.assertEqual(row.solved, 1)
        self.assertEqual(row.penalty, 85)
        self.assertEqual(row.cells["A"].attempts, 2)
        self.assertEqual(row.cells["A"].minutes, 45)

    def test_icpc_compile_errors_are_not_penalised(self):
        contest = self.make_contest(Contest.Scoring.ICPC)
        self.submit(contest, self.alice, self.problems[0], "CE", 5)
        self.submit(contest, self.alice, self.problems[0], "CE", 6)
        self.submit(contest, self.alice, self.problems[0], "AC", 30)

        row = next(r for r in scoreboard.build(contest)["rows"]
                   if r.user == self.alice)
        self.assertEqual(row.penalty, 30)

    def test_icpc_unsolved_attempts_cost_nothing(self):
        contest = self.make_contest(Contest.Scoring.ICPC)
        self.submit(contest, self.alice, self.problems[0], "AC", 10)
        self.submit(contest, self.alice, self.problems[1], "WA", 20)
        self.submit(contest, self.alice, self.problems[1], "WA", 30)

        row = next(r for r in scoreboard.build(contest)["rows"]
                   if r.user == self.alice)
        self.assertEqual(row.solved, 1)
        self.assertEqual(row.penalty, 10)

    def test_icpc_ranking_prefers_more_solved_then_less_penalty(self):
        contest = self.make_contest(Contest.Scoring.ICPC)
        # bob solves one problem fast; alice solves two slowly
        self.submit(contest, self.bob, self.problems[0], "AC", 5)
        self.submit(contest, self.alice, self.problems[0], "AC", 100)
        self.submit(contest, self.alice, self.problems[1], "AC", 150)

        rows = scoreboard.build(contest)["rows"]
        self.assertEqual(rows[0].user, self.alice)
        self.assertEqual(rows[0].rank, 1)
        self.assertEqual(rows[1].user, self.bob)
        self.assertEqual(rows[1].rank, 2)

    # --- IOI -----------------------------------------------------------

    def test_ioi_takes_the_best_score_per_problem(self):
        contest = self.make_contest(Contest.Scoring.IOI)
        self.submit(contest, self.alice, self.problems[0], "PA", 10, score=30)
        self.submit(contest, self.alice, self.problems[0], "PA", 20, score=70)
        # a later worse submission must not reduce the score
        self.submit(contest, self.alice, self.problems[0], "WA", 30, score=0)

        row = next(r for r in scoreboard.build(contest)["rows"]
                   if r.user == self.alice)
        self.assertEqual(row.total, 70)

    def test_ioi_ties_broken_by_who_got_there_first(self):
        contest = self.make_contest(Contest.Scoring.IOI)
        self.submit(contest, self.bob, self.problems[0], "AC", 200, score=100)
        self.submit(contest, self.alice, self.problems[0], "AC", 20, score=100)

        rows = scoreboard.build(contest)["rows"]
        self.assertEqual(rows[0].user, self.alice)
        self.assertEqual(rows[1].user, self.bob)
        # equal totals but different times still get distinct ranks only if
        # the tie-break separates them; ranks are shared on equal totals
        self.assertEqual(rows[0].rank, 1)
        self.assertEqual(rows[1].rank, 1)

    # --- freeze ---------------------------------------------------------

    def test_freeze_hides_late_results_from_students_but_not_staff(self):
        # end in 10 minutes, freeze the last 30 -> we are inside the freeze
        contest = self.make_contest(Contest.Scoring.ICPC, freeze_minutes=30)
        contest.end_time = timezone.now() + timedelta(minutes=10)
        contest.save()
        self.assertTrue(contest.is_frozen)

        minutes_now = int((timezone.now() - self.start).total_seconds() // 60)
        self.submit(contest, self.alice, self.problems[0], "AC", 10)
        self.submit(contest, self.alice, self.problems[1], "AC", minutes_now - 1)

        student = scoreboard.build(contest, viewer=self.bob)
        row = next(r for r in student["rows"] if r.user == self.alice)
        self.assertTrue(student["frozen"])
        self.assertEqual(row.solved, 1)              # the late solve is hidden
        self.assertEqual(row.cells["B"].pending, 1)

        staff = User.objects.create_user("teacher", is_staff=True)
        live = scoreboard.build(contest, viewer=staff)
        row = next(r for r in live["rows"] if r.user == self.alice)
        self.assertFalse(live["frozen"])
        self.assertEqual(row.solved, 2)

    def test_practice_submissions_never_reach_the_scoreboard(self):
        contest = self.make_contest(Contest.Scoring.ICPC)
        submission = self.submit(contest, self.alice, self.problems[0], "AC", 10)
        Submission.objects.filter(pk=submission.pk).update(counts_for_ranking=False)

        row = next(r for r in scoreboard.build(contest)["rows"]
                   if r.user == self.alice)
        self.assertEqual(row.solved, 0)

    def test_hidden_participants_are_off_the_public_board(self):
        contest = self.make_contest(Contest.Scoring.IOI)
        Participation.objects.filter(contest=contest, user=self.bob).update(
            is_hidden=True)
        usernames = [r.user.username for r in scoreboard.build(contest)["rows"]]
        self.assertEqual(usernames, ["alice"])


class StatementRenderingTests(TestCase):
    """Maths must survive Markdown, and untrusted HTML must not survive at all."""

    def render(self, text, fmt="md"):
        from core.rendering import render_statement
        return render_statement(text, fmt)

    def test_math_is_not_mangled_by_markdown(self):
        out = self.render(r"$a_i \le 10^5$ and $b_j$")
        self.assertIn(r"$a_i \le 10^5$", out)
        self.assertIn("$b_j$", out)
        self.assertNotIn("<em>", out)

    def test_emphasis_still_works_outside_math(self):
        out = self.render("$a_i$ and _emphasis_")
        self.assertIn("<em>emphasis</em>", out)
        self.assertIn("$a_i$", out)

    def test_display_math_survives(self):
        out = self.render(r"$$\sum_{i=1}^{n} a_i$$")
        self.assertIn(r"\sum_{i=1}^{n}", out)

    def test_scripts_are_stripped(self):
        out = self.render("hi <script>alert(1)</script> there", "html")
        self.assertNotIn("script", out.lower())
        self.assertIn("hi", out)

    def test_javascript_urls_are_stripped(self):
        out = self.render('<a href="javascript:alert(1)">x</a>', "html")
        self.assertNotIn("javascript:", out)

    def test_event_handlers_are_stripped(self):
        out = self.render('<p onclick="evil()">text</p>', "html")
        self.assertNotIn("onclick", out)
        self.assertIn("text", out)

    def test_greek_is_preserved(self):
        out = self.render("Υπολογίστε το **άθροισμα**")
        self.assertIn("Υπολογίστε", out)
        self.assertIn("<strong>άθροισμα</strong>", out)


class StatementAccessTests(TestCase):
    """A contest statement PDF must not be reachable before the contest opens."""

    def setUp(self):
        from core.models import Statement
        self.problem = Problem.objects.create(code="secret", title="Secret",
                                              is_public=False, max_score=100)
        Statement.objects.create(problem=self.problem, language="el",
                                 body="κείμενο", is_default=True)
        self.student = User.objects.create_user("student", password="pw-12345678")

    def test_unstarted_contest_problem_is_sealed(self):
        contest = Contest.objects.create(
            name="Later", slug="later",
            start_time=timezone.now() + timedelta(hours=2),
            end_time=timezone.now() + timedelta(hours=5), is_listed=True)
        ContestProblem.objects.create(contest=contest, problem=self.problem, label="A")
        Participation.objects.create(contest=contest, user=self.student)

        self.client.login(username="student", password="pw-12345678")
        page = self.client.get("/contests/later/A/")
        self.assertContains(page, "sealed")
        self.assertNotContains(page, "κείμενο")
        # and the PDF route must refuse too, not just the page
        self.assertEqual(self.client.get("/contests/later/A/statement/el.pdf").status_code,
                         404)

    def test_non_public_problem_is_not_readable_directly(self):
        self.client.login(username="student", password="pw-12345678")
        self.assertEqual(self.client.get("/problems/secret/").status_code, 404)
        self.assertEqual(
            self.client.get("/problems/secret/statement/el.pdf").status_code, 404)


class SubmissionCapTests(TestCase):
    """The hourly cap must stop a flood without blocking normal use."""

    def setUp(self):
        from django.test import override_settings
        self.problem = Problem.objects.create(code="cap", title="Cap", test_count=1,
                                              is_public=True, max_score=100)
        (self.problem.package_dir).mkdir(parents=True, exist_ok=True)
        import json as _json
        (self.problem.package_dir / "problem.json").write_text(_json.dumps({
            "code": "cap", "subtasks": [
                {"index": 1, "points": 100, "aggregation": "min", "tests": ["01"]}]}))
        tests = self.problem.package_dir / "tests"
        tests.mkdir(exist_ok=True)
        (tests / "01.in").write_text("1\n")
        (tests / "01.ans").write_text("1\n")
        self.user = User.objects.create_user("flood", password="pw-12345678")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.problem.package_dir, ignore_errors=True)

    def test_hourly_cap_blocks_after_limit(self):
        from django.test import override_settings
        # No cooldown, cap of 3, so we can hit the cap deterministically.
        with override_settings(SUBMIT_COOLDOWN_SECONDS=0, SUBMIT_HOURLY_CAP=3,
                               OJ_JUDGE_INLINE=False, JUDGE_INLINE=False):
            self.client.login(username="flood", password="pw-12345678")
            made = 0
            for _ in range(3):
                self.client.post("/problems/cap/submit/",
                                 {"language": "cpp17", "source": "int main(){}"})
                made += 1
            self.assertEqual(Submission.objects.filter(user=self.user).count(), 3)
            # The 4th within the hour is refused (redirect, no new row).
            self.client.post("/problems/cap/submit/",
                             {"language": "cpp17", "source": "int main(){}"})
            self.assertEqual(Submission.objects.filter(user=self.user).count(), 3)

    def test_staff_are_exempt_from_the_cap(self):
        from django.test import override_settings
        staff = User.objects.create_user("teach", password="pw-12345678",
                                         is_staff=True)
        with override_settings(SUBMIT_COOLDOWN_SECONDS=0, SUBMIT_HOURLY_CAP=2,
                               JUDGE_INLINE=False):
            self.client.login(username="teach", password="pw-12345678")
            for _ in range(4):
                self.client.post("/problems/cap/submit/",
                                 {"language": "cpp17", "source": "int main(){}"})
            self.assertEqual(Submission.objects.filter(user=staff).count(), 4)


class RunCodeTests(TestCase):
    """Run Code: compile + run on custom input, ungraded, rate-limited."""

    def setUp(self):
        import json as _json
        self.problem = Problem.objects.create(code="runp", title="Run",
                                              is_public=True, max_score=100)
        self.problem.package_dir.mkdir(parents=True, exist_ok=True)
        (self.problem.package_dir / "problem.json").write_text(_json.dumps({
            "code": "runp", "subtasks": [
                {"index": 1, "points": 100, "aggregation": "min", "tests": ["01"]}]}))
        t = self.problem.package_dir / "tests"; t.mkdir(exist_ok=True)
        (t / "01.in").write_text("1\n"); (t / "01.ans").write_text("1\n")
        self.user = User.objects.create_user("runner", password="pw-12345678")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.problem.package_dir, ignore_errors=True)

    def _post(self, client, **kw):
        data = {"language": "cpp17", "source": "int main(){}", "stdin": ""}
        data.update(kw)
        return client.post("/problems/runp/run/", data)

    def test_successful_run_returns_stdout(self):
        from django.test import override_settings
        with override_settings(OJ_SANDBOX="rlimit"):
            self.client.login(username="runner", password="pw-12345678")
            src = ('#include <iostream>\nint main(){int a,b;std::cin>>a>>b;'
                   'std::cout<<a+b;}')
            r = self._post(self.client, source=src, stdin="2 3\n")
            d = r.json()
            self.assertEqual(d["status"], "ok")
            self.assertEqual(d["stdout"].strip(), "5")

    def test_compile_error_reported(self):
        self.client.login(username="runner", password="pw-12345678")
        r = self._post(self.client, source="int main(){ broken")
        self.assertEqual(r.json()["status"], "compile_error")

    def test_empty_source_rejected(self):
        self.client.login(username="runner", password="pw-12345678")
        self.assertEqual(self._post(self.client, source="  ").json()["status"], "error")

    def test_get_not_allowed(self):
        self.client.login(username="runner", password="pw-12345678")
        self.assertEqual(self.client.get("/problems/runp/run/").status_code, 405)

    def test_login_required(self):
        r = self._post(self.client)
        self.assertIn(r.status_code, (302, 301))

    def test_per_minute_rate_limit(self):
        from django.test import override_settings
        with override_settings(RUN_PER_MINUTE=2, RUN_HOURLY_CAP=100, OJ_SANDBOX="rlimit"):
            self.client.login(username="runner", password="pw-12345678")
            got = [self._post(self.client, source="int main(){}").json()["status"]
                   for _ in range(4)]
            self.assertEqual(got.count("rate_limited"), 2)

    def test_staff_exempt_from_rate_limit(self):
        from django.test import override_settings
        staff = User.objects.create_user("runstaff", password="pw-12345678",
                                         is_staff=True)
        with override_settings(RUN_PER_MINUTE=1, RUN_HOURLY_CAP=1, OJ_SANDBOX="rlimit"):
            self.client.login(username="runstaff", password="pw-12345678")
            got = [self._post(self.client, source="int main(){}").json()["status"]
                   for _ in range(3)]
            self.assertNotIn("rate_limited", got)

    def test_run_does_not_count_as_submission(self):
        from django.test import override_settings
        with override_settings(OJ_SANDBOX="rlimit"):
            self.client.login(username="runner", password="pw-12345678")
            self._post(self.client, source="int main(){}")
            self.assertEqual(Submission.objects.filter(user=self.user).count(), 0)


class RunCodeSampleTests(TestCase):
    """Empty custom-input box runs against the problem's sample input."""

    ECHO_FIRST = ('#include <iostream>\nint main(){long long n;std::cin>>n;'
                  'std::cout<<n;}')  # prints the first number it reads

    def _make(self, code, spec_extra=None):
        import json as _json
        p = Problem.objects.create(code=code, title=code, is_public=True, max_score=100)
        p.package_dir.mkdir(parents=True, exist_ok=True)
        spec = {"code": code, "subtasks": [
            {"index": 1, "points": 100, "aggregation": "min", "tests": ["01"]}]}
        if spec_extra:
            spec.update(spec_extra)
        (p.package_dir / "problem.json").write_text(_json.dumps(spec))
        t = p.package_dir / "tests"; t.mkdir(exist_ok=True)
        (t / "01.in").write_text("42\n7\n")
        (t / "01.ans").write_text("42\n")
        return p

    def tearDown(self):
        import shutil
        for p in Problem.objects.all():
            shutil.rmtree(p.package_dir, ignore_errors=True)

    def test_empty_box_uses_first_test(self):
        from django.test import override_settings
        p = self._make("samp1")
        u = User.objects.create_user("s1", password="pw-12345678")
        with override_settings(OJ_SANDBOX="rlimit"):
            self.client.login(username="s1", password="pw-12345678")
            r = self.client.post("/problems/samp1/run/",
                                 {"language": "cpp17", "source": self.ECHO_FIRST,
                                  "stdin": ""})
            d = r.json()
            self.assertEqual(d["status"], "ok")
            self.assertEqual(d["stdout"].strip(), "42")   # first number of 01.in

    def test_explicit_input_overrides_sample(self):
        from django.test import override_settings
        p = self._make("samp2")
        u = User.objects.create_user("s2", password="pw-12345678")
        with override_settings(OJ_SANDBOX="rlimit"):
            self.client.login(username="s2", password="pw-12345678")
            r = self.client.post("/problems/samp2/run/",
                                 {"language": "cpp17", "source": self.ECHO_FIRST,
                                  "stdin": "99\n"})
            self.assertEqual(r.json()["stdout"].strip(), "99")

    def test_explicit_sample_input_field_wins(self):
        from django.test import override_settings
        p = self._make("samp3", {"sample_input": "500\n"})
        u = User.objects.create_user("s3", password="pw-12345678")
        with override_settings(OJ_SANDBOX="rlimit"):
            self.client.login(username="s3", password="pw-12345678")
            r = self.client.post("/problems/samp3/run/",
                                 {"language": "cpp17", "source": self.ECHO_FIRST,
                                  "stdin": ""})
            self.assertEqual(r.json()["stdout"].strip(), "500")

    def test_hide_sample_input_opt_out(self):
        from django.test import override_settings
        p = self._make("samp4", {"hide_sample_input": True})
        u = User.objects.create_user("s4", password="pw-12345678")
        with override_settings(OJ_SANDBOX="rlimit"):
            self.client.login(username="s4", password="pw-12345678")
            # empty box, no sample offered -> program reads nothing -> prints 0/garbage,
            # but crucially the hidden 42 is NOT fed in.
            r = self.client.post("/problems/samp4/run/",
                                 {"language": "cpp17", "source": self.ECHO_FIRST,
                                  "stdin": ""})
            self.assertNotEqual(r.json().get("stdout", "").strip(), "42")

    def test_sample_not_in_page_when_hidden(self):
        p = self._make("samp5", {"hide_sample_input": True})
        u = User.objects.create_user("s5", password="pw-12345678")
        self.client.login(username="s5", password="pw-12345678")
        html = self.client.get("/problems/samp5/").content.decode()
        self.assertNotIn("42", html.split("run-stdin")[1][:200]
                         if "run-stdin" in html else "")


class RunCodeQueueTests(RunCodeTests):
    """With a real worker setup, Run Code is queued and answered by runjudge."""

    def test_queued_then_answered_by_worker(self):
        from django.core.management import call_command
        from django.test import override_settings
        from core.models import RunJob
        with override_settings(JUDGE_INLINE=False):
            self.client.login(username="runner", password="pw-12345678")
            src = '#include <iostream>\nint main(){int a,b;std::cin>>a>>b;std::cout<<a*b;}'
            d = self._post(self.client, source=src, stdin="6 7\n").json()
            self.assertEqual(d["status"], "queued")
            self.assertEqual(self.client.get(d["poll_url"]).json()["status"], "queued")

            call_command("runjudge", "--once", stdout=open("/dev/null", "w"))

            done = self.client.get(d["poll_url"]).json()
            self.assertEqual((done["status"], done["stdout"].strip()), ("ok", "42"))
            self.assertEqual(RunJob.objects.get().status, RunJob.Status.DONE)

    def test_other_users_cannot_read_a_run(self):
        from django.test import override_settings
        with override_settings(JUDGE_INLINE=False):
            self.client.login(username="runner", password="pw-12345678")
            url = self._post(self.client, source="int main(){}").json()["poll_url"]
            User.objects.create_user("snoop", password="pw-12345678")
            self.client.login(username="snoop", password="pw-12345678")
            self.assertEqual(self.client.get(url).status_code, 404)


class RegistrationTests(TestCase):

    def test_self_registration_logs_the_student_in(self):
        r = self.client.post("/accounts/register/", {
            "username": "newstudent",
            "password1": "Very-long-pw-123", "password2": "Very-long-pw-123"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(int(self.client.session["_auth_user_id"]),
                         User.objects.get(username="newstudent").pk)


class TagTests(TestCase):
    """Problem tags: seeded list, package import, student filter."""

    SEEDED = ["simulation", "if-else", "loops", "arrays", "2d-arrays",
              "functions", "sorting", "searching", "structures", "ad-hoc"]

    def setUp(self):
        from core.models import Tag
        self.Tag = Tag
        self.loops = Tag.objects.get(slug="loops")
        self.arrays = Tag.objects.get(slug="arrays")
        self.p1 = Problem.objects.create(code="sumloop", title="Sum", is_public=True)
        self.p2 = Problem.objects.create(code="grid", title="Grid", is_public=True)
        self.secret = Problem.objects.create(code="hidden", title="Hidden")
        self.p1.tags.add(self.loops)
        self.p2.tags.add(self.arrays)
        self.secret.tags.add(self.Tag.objects.get(slug="sorting"))

    def test_starting_tags_exist_in_order(self):
        self.assertEqual(list(self.Tag.objects.values_list("slug", flat=True)), self.SEEDED)
        self.assertEqual(self.Tag.objects.get(slug="if-else").name, "if...else")

    def test_list_filters_by_tag(self):
        page = self.client.get("/?tag=loops").content.decode()
        self.assertIn("sumloop", page)
        self.assertNotIn("/problems/grid/", page)

    def test_filter_bar_offers_only_tags_on_visible_problems(self):
        page = self.client.get("/").content.decode()
        self.assertIn("?tag=loops", page)
        self.assertNotIn("?tag=sorting", page)      # only on a draft problem
        self.assertNotIn("?tag=searching", page)    # on no problem at all

    def test_unknown_tag_is_404(self):
        self.assertEqual(self.client.get("/?tag=nope").status_code, 404)

    def test_import_reads_tags_from_problem_json(self):
        import json, shutil, tempfile
        from pathlib import Path
        from core.packages import import_package
        src = Path(tempfile.mkdtemp())
        try:
            (src / "tests").mkdir()
            (src / "tests" / "01.in").write_text("1\n")
            (src / "tests" / "01.ans").write_text("1\n")
            (src / "problem.json").write_text(json.dumps({
                "code": "tagged", "title": "Tagged",
                "tags": ["Loops", "2d-arrays", "if...else", "recursion"]}))
            problem, warnings, _ = import_package(src)
            self.assertEqual(sorted(problem.tags.values_list("slug", flat=True)),
                             ["2d-arrays", "if-else", "loops"])
            self.assertTrue(any("recursion" in w for w in warnings), warnings)

            # Re-importing without "tags" keeps what the admin chose.
            spec = json.loads((src / "problem.json").read_text())
            del spec["tags"]
            (src / "problem.json").write_text(json.dumps(spec))
            problem, _, _ = import_package(src)
            self.assertEqual(problem.tags.count(), 3)
        finally:
            shutil.rmtree(src, ignore_errors=True)
            shutil.rmtree(Problem.objects.get(code="tagged").package_dir, ignore_errors=True)

    def test_admin_can_tag_a_problem(self):
        User.objects.create_superuser("teacher", password="pw-12345678")
        self.client.login(username="teacher", password="pw-12345678")
        page = self.client.get(f"/admin/core/problem/{self.p1.pk}/change/").content.decode()
        self.assertIn('name="tags"', page)
        self.assertEqual(self.client.get("/admin/core/tag/").status_code, 200)


class LanguageTests(TestCase):
    """English by default, Greek on request, chosen per browser."""

    def setUp(self):
        Problem.objects.create(code="p1", title="P1", is_public=True)

    def test_english_by_default_even_for_greek_browsers(self):
        page = self.client.get("/", HTTP_ACCEPT_LANGUAGE="el").content.decode()
        self.assertIn('<html lang="en">', page)
        self.assertIn(">Problems<", page)

    def test_switch_to_greek_and_back(self):
        r = self.client.post("/i18n/setlang/", {"language": "el", "next": "/"})
        self.assertEqual(r.status_code, 302)
        page = self.client.get("/").content.decode()
        self.assertIn('<html lang="el">', page)
        self.assertIn(">Προβλήματα<", page)
        self.client.post("/i18n/setlang/", {"language": "en", "next": "/"})
        self.assertIn(">Problems<", self.client.get("/").content.decode())

    def test_greek_messages_from_code(self):
        self.client.post("/i18n/setlang/", {"language": "el", "next": "/"})
        r = self.client.post("/accounts/register/", {
            "username": "maria", "password1": "Very-long-pw-123",
            "password2": "Very-long-pw-123"}, follow=True)
        self.assertIn("Καλώς ήρθες", r.content.decode())

    def test_greek_translation_is_complete(self):
        # Every entry after the header needs a non-empty msgstr (or msgstr[n]),
        # and none may be marked fuzzy, which gettext silently ignores.
        import re
        from django.conf import settings
        text = (settings.BASE_DIR / "locale/el/LC_MESSAGES/django.po").read_text()
        blocks = [b for b in text.split("\n\n") if "msgid" in b][1:]
        empty = [b for b in blocks
                 if re.search(r'^msgstr(\[\d\])? ""\n(?!")', b + "\n", re.M)]
        self.assertEqual(empty, [])
        self.assertNotIn("#, fuzzy", text.split("\n\n", 1)[1])

    def test_unknown_language_cookie_falls_back_to_english(self):
        self.client.cookies["django_language"] = "fr"
        self.assertIn(">Problems<", self.client.get("/").content.decode())


class TagLanguageTests(TestCase):

    def test_tags_show_greek_names_in_greek(self):
        from core.models import Tag
        p = Problem.objects.create(code="p1", title="P1", is_public=True)
        p.tags.add(Tag.objects.get(slug="loops"))
        self.assertIn(">Loops<", self.client.get("/").content.decode())
        self.client.post("/i18n/setlang/", {"language": "el", "next": "/"})
        self.assertIn(">Δομές επανάληψης<", self.client.get("/").content.decode())


class EditAgainTests(TestCase):
    """Opening an earlier submission in the editor, and never losing code."""

    CODE = "int main(){ return 42; } // <mine>"

    def setUp(self):
        self.problem = Problem.objects.create(code="again", title="Again", is_public=True)
        self.other = Problem.objects.create(code="other", title="Other", is_public=True)
        self.user = User.objects.create_user("stu", password="pw-12345678")
        self.submission = self.make(self.user)
        self.client.force_login(self.user)

    def make(self, user, **kw):
        fields = {"problem": self.problem, "language": "py3", "source": self.CODE,
                  "status": Submission.Status.DONE, "verdict": "PA",
                  "score": 37.25, "max_score": 100}
        fields.update(kw)
        return Submission.objects.create(user=user, **fields)

    def make_contest(self, slug="c", hours=(-1, 1), **kw):
        now = timezone.now()
        contest = Contest.objects.create(
            name=slug, slug=slug, is_listed=True,
            start_time=now + timedelta(hours=hours[0]),
            end_time=now + timedelta(hours=hours[1]), **kw)
        ContestProblem.objects.create(contest=contest, problem=self.problem, label="A")
        Participation.objects.create(contest=contest, user=self.user)
        return contest

    def editor(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.context["form"]

    def test_result_page_leads_back_to_the_editor(self):
        page = self.client.get(self.submission.get_absolute_url())
        url = f"/problems/again/?from={self.submission.pk}#submit"
        self.assertContains(page, f'href="{url}"')
        form = self.editor(url)
        self.assertEqual(form["source"].value(), self.CODE)
        self.assertEqual(form["language"].value(), "py3")

    def test_only_own_code_for_this_problem_loads(self):
        theirs = self.make(User.objects.create_user("rival"), source="SECRET")
        elsewhere = self.make(self.user, problem=self.other, source="ELSEWHERE")
        for value in (theirs.pk, elsewhere.pk, 999999, "abc", "", "9" * 40, "-1", "²"):
            with self.subTest(value=value):
                self.assertFalse(self.editor(f"/problems/again/?from={value}")["source"].value())
        self.client.logout()
        page = self.client.get(f"/problems/again/?from={self.submission.pk}")
        self.assertNotContains(page, "return 42")

    def test_contest_code_goes_back_to_the_contest(self):
        contest = self.make_contest()
        self.problem.is_public = False
        self.problem.save()
        submission = self.make(self.user, contest=contest)
        url = submission.edit_url_for(self.user)
        self.assertEqual(url, f"/contests/c/A/?from={submission.pk}#submit")
        self.assertEqual(self.editor(url)["source"].value(), self.CODE)

    def test_no_edit_link_when_nothing_accepts_it(self):
        contest = self.make_contest(hours=(-3, -1), practice_after_end=False)
        self.problem.is_public = False
        self.problem.save()
        submission = self.make(self.user, contest=contest)
        self.assertIsNone(submission.edit_url_for(self.user))
        self.assertNotContains(self.client.get(submission.get_absolute_url()), "?from=")

    def test_refused_submission_keeps_code_and_statement(self):
        from core.models import Statement
        Statement.objects.create(problem=self.problem, language="en", body="STATEMENT")
        self.make_contest()
        for url in ("/problems/again/submit/", "/contests/c/A/submit/"):
            with self.subTest(url=url, why="cooldown"), \
                    self.settings(SUBMIT_COOLDOWN_SECONDS=60):
                page = self.client.post(url, {"language": "py3", "source": "KEEP ME"})
                self.assertContains(page, "KEEP ME")
                self.assertContains(page, "STATEMENT")
            with self.subTest(url=url, why="too large"), self.settings(MAX_SOURCE_BYTES=5):
                page = self.client.post(url, {"language": "py3", "source": "KEEP ME"})
                self.assertContains(page, "KEEP ME")
                self.assertContains(page, "STATEMENT")
        self.assertEqual(Submission.objects.count(), 1)

    def test_links_on_a_refused_page_still_work(self):
        page = self.client.get("/problems/again/submit/?lang=el&from=1")
        self.assertRedirects(page, "/problems/again/?lang=el&from=1")
        self.assertRedirects(self.client.get("/problems/again/submit/"), "/problems/again/")

    def test_verdict_only_contest_hides_scores_until_the_end(self):
        contest = self.make_contest(feedback="minimal")
        Submission.objects.all().delete()
        submission = self.make(self.user, contest=contest)
        pages = [submission.get_absolute_url(), "/submissions/", "/contests/c/",
                 "/contests/c/A/", "/problems/again/", "/",
                 f"/submissions/{submission.pk}/status/"]
        for url in pages:
            with self.subTest(url=url):
                self.assertNotContains(self.client.get(url), "37.25")
        Contest.objects.update(end_time=timezone.now() - timedelta(minutes=1))
        self.assertContains(self.client.get(submission.get_absolute_url()), "37.25")


class FormulaEscapingTests(TestCase):

    def test_formula_is_text_not_markup(self):
        from core.rendering import render_statement
        self.assertIn("$a&lt;b$", render_statement("if $a<b$ then"))
        self.assertIn("$a&lt;b$", render_statement("<p>$a&lt;b$</p>", "html"))
        self.assertNotIn("<img", render_statement("$<img src=x onerror=alert(1)>$"))


class CheckerTests(TestCase):
    """The streaming checkers agree with the plain definition."""

    def check(self, kind, got, want, **options):
        import tempfile
        from pathlib import Path
        from judge import checkers
        with tempfile.TemporaryDirectory() as tmp:
            out, ans = Path(tmp, "out"), Path(tmp, "ans")
            out.write_bytes(got.encode())
            ans.write_bytes(want.encode())
            return checkers.run_checker({"type": kind, **options}, ans, out, ans)

    def test_token(self):
        from unittest import mock
        cases = [("1 2 3", "1 2 3\n", 1), ("1\r\n2\n\n3  ", "1 2 3", 1), ("", "", 1),
                 ("", "1", 0), ("1 2", "1 2 3", 0), ("1 2 3 4", "1 2 3", 0),
                 ("1 9 3", "1 2 3", 0), ("12 3", "1 23", 0), ("γειά σου", "γειά σου", 1)]
        for chunk in (1, 2, 3, 1 << 20):            # token split across reads
            with mock.patch("judge.checkers._CHUNK", chunk):
                for got, want, score in cases:
                    with self.subTest(got=got, want=want, chunk=chunk):
                        self.assertEqual(self.check("token", got, want).score, score)

    def test_exact(self):
        for got, want, score in [("a b\n", "a b", 1), ("a b \r\nc\n\n\n", "a b\nc", 1),
                                 ("a  b", "a b", 0), ("a\n\nb", "a\nb", 0),
                                 ("a\n\nb\n", "a\n\nb", 1), ("a", "a\nb", 0), ("\n\n", "", 1)]:
            with self.subTest(got=got, want=want):
                self.assertEqual(self.check("exact", got, want).score, score)

    def test_float(self):
        for got, want, score in [("0.3333333", "0.33333333", 1), ("1.1", "1.2", 0),
                                 ("nan", "1", 0), ("x", "1", 0), ("1000000.5", "1000000.4", 1),
                                 ("1 2", "1", 0)]:
            with self.subTest(got=got, want=want):
                self.assertEqual(self.check("float", got, want).score, score)

    def test_message_is_short_even_for_a_huge_token(self):
        self.assertLess(len(self.check("token", "7" * 100000, "1").message), 200)


class BundledProblemTests(TestCase):
    """Every problem shipped in the repository imports without a warning."""

    def test_import(self):
        import tempfile
        from pathlib import Path
        from django.conf import settings
        from core.packages import import_package
        folders = sorted(p.parent for p in (settings.REPO_ROOT / "problems").glob("*/problem.json")
                         if (p.parent / "statement.el.md").exists())
        self.assertGreaterEqual(len(folders), 4)
        with tempfile.TemporaryDirectory() as tmp, self.settings(PROBLEM_ROOT=Path(tmp)):
            for folder in folders:
                with self.subTest(problem=folder.name):
                    problem, warnings, _ = import_package(folder)
                    self.assertEqual(warnings, [])
                    self.assertEqual(problem.max_score, 100)
                    self.assertEqual(problem.tags.count(), 1)
                    self.assertEqual(problem.statements.count(), 2)


class HiddenAnswerTests(TestCase):
    """Students never read the expected answer of a hidden test."""

    def setUp(self):
        import json
        from core.models import SubmissionSubtask, SubmissionTest
        self.problem = Problem.objects.create(code="hideans", title="H", is_public=True)
        self.problem.package_dir.mkdir(parents=True, exist_ok=True)
        self.write = lambda **kw: (self.problem.package_dir / "problem.json").write_text(
            json.dumps({"code": "hideans", "subtasks": [
                {"index": 1, "points": 100, "tests": ["01", "02"]}], **kw}))
        self.write()
        self.student = User.objects.create_user("stu")
        self.submission = Submission.objects.create(
            user=self.student, problem=self.problem, language="cpp17", source="x",
            status=Submission.Status.DONE, verdict="WA", max_score=100)
        subtask = SubmissionSubtask.objects.create(
            submission=self.submission, index=1, points=100, verdict="WA")
        for name, verdict, message in [
                ("01", "WA", "token 1: expected 'SAMPLE', got '7'"),
                ("02", "WA", "token 4: expected 'SECRET-A', got 'SECRET-B'"),
                ("03", "WA", "expected 987 tokens, got 3"),
                ("04", "WA", "token 2: expected 3.25, got 3.5 (delta 0.25)"),
                ("05", "WA", "output does not match exactly"),
                ("06", "WA", "custom checker says SECRET-C"),
                ("07", "PA", "0.5 SECRET-D"), ("08", "AC", "SECRET-E"),
                ("09", "IE", "checker failed: SECRET-F"),
                ("10", "RE", "Segmentation fault (signal 11)")]:
            SubmissionTest.objects.create(subtask=subtask, name=name, verdict=verdict,
                                          message=message)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.problem.package_dir, ignore_errors=True)

    def page(self, user):
        self.client.force_login(user)
        return self.client.get(self.submission.get_absolute_url())

    def test_student_view(self):
        page = self.page(self.student)
        for secret in ("SECRET", "987", "3.25", "delta"):
            self.assertNotContains(page, secret)
        for shown in ("SAMPLE", "First difference at value 4", "First difference at value 2",
                      "too many or too few", "Segmentation fault"):
            self.assertContains(page, shown)

    def test_sample_is_hidden_when_its_input_is_not_shown(self):
        for option in ({"hide_sample_input": True}, {"sample_input": "1 2"}):
            with self.subTest(option=option):
                self.write(**option)
                self.assertNotContains(self.page(self.student), "SAMPLE")

    def test_staff_view_is_complete(self):
        page = self.page(User.objects.create_user("boss", is_staff=True))
        for text in ("SECRET-A", "SECRET-F", "expected 987 tokens"):
            self.assertContains(page, text)

    def test_each_verdict_says_what_to_try_next(self):
        from core.models import SubmissionTest
        for verdict, text in (("AC", "passed every test"), ("WA", "Print only what"),
                              ("TLE", "every loop ends"), ("MLE", "too much memory"),
                              ("RE", "division by zero"), ("CE", "first error"),
                              ("OLE", "far too much"), ("IE", None), ("SK", None)):
            with self.subTest(verdict=verdict):
                Submission.objects.update(verdict=verdict)
                page = self.page(self.student)
                if text:
                    self.assertContains(page, text)
                else:
                    self.assertNotContains(page, 'class="advice"')
        # Partial: talk about the first test that failed.
        Submission.objects.update(verdict="PA")
        self.assertContains(self.page(self.student), "Print only what")
        SubmissionTest.objects.filter(name="01").update(verdict="AC")
        SubmissionTest.objects.filter(name="02").update(verdict="TLE")
        self.assertContains(self.page(self.student), "every loop ends")
        # A contest that hides the tests must not reveal why one failed.
        from django.utils import timezone
        from datetime import timedelta
        now = timezone.now()
        Submission.objects.update(contest=Contest.objects.create(
            name="C", slug="c-advice", start_time=now - timedelta(hours=1),
            end_time=now + timedelta(hours=1), feedback="subtask"))
        page = self.page(self.student)
        self.assertContains(page, "Print only what")
        self.assertNotContains(page, "every loop ends")

    def test_judge_exception_is_not_shown_to_students(self):
        Submission.objects.update(message="FileNotFoundError: /srv/oj/problems/x")
        self.assertNotContains(self.page(self.student), "/srv/oj")
        self.assertContains(self.page(self.student), "please tell your teacher")
        self.assertContains(self.page(User.objects.create_user("b", is_staff=True)), "/srv/oj")


class PasswordTests(TestCase):

    OLD, NEW = "Old-pw-123456", "New-pw-654321"

    def setUp(self):
        self.student = User.objects.create_user("maria", password=self.OLD)
        self.boss = User.objects.create_superuser("boss", password=self.OLD)

    def make_link(self, actor, target):
        self.client.force_login(actor)
        page = self.client.post("/admin/auth/user/", {
            "action": "create_password_links", "_selected_action": [target.pk]}, follow=True)
        import re
        found = re.search(r"<code>http://testserver(/accounts/reset/[^<]+)</code>",
                          page.content.decode())
        self.client.logout()
        return found[1] if found else None

    def set_password(self, link):
        form = self.client.get(link, follow=True)
        return self.client.post(form.request["PATH_INFO"], {
            "new_password1": self.NEW, "new_password2": self.NEW}, follow=True)

    def can_sign_in(self, username, password):
        ok = self.client.login(username=username, password=password)
        self.client.logout()
        return ok

    def test_student_changes_own_password(self):
        self.assertEqual(self.client.get("/accounts/password/").status_code, 302)
        self.client.force_login(self.student)
        self.assertContains(self.client.get("/"), 'href="/accounts/password/"')
        data = {"new_password1": self.NEW, "new_password2": self.NEW}
        self.client.post("/accounts/password/", {"old_password": "wrong", **data})
        self.assertFalse(self.can_sign_in("maria", self.NEW))
        self.client.force_login(self.student)
        page = self.client.post("/accounts/password/", {"old_password": self.OLD, **data},
                                follow=True)
        self.assertContains(page, "Your password has been changed.")
        self.assertContains(page, "Sign out")                 # still signed in
        self.assertTrue(self.can_sign_in("maria", self.NEW))

    def test_link_works_exactly_once(self):
        link = self.make_link(self.boss, self.student)
        self.assertContains(self.set_password(link), "Your new password is set")
        self.assertTrue(self.can_sign_in("maria", self.NEW))
        self.assertFalse(self.can_sign_in("maria", self.OLD))
        self.assertContains(self.client.get(link, follow=True), "already used")

    def test_link_expires(self):
        link = self.make_link(self.boss, self.student)
        with self.settings(PASSWORD_RESET_TIMEOUT=-1):
            self.assertContains(self.client.get(link, follow=True), "expired")

    def test_link_is_for_that_student_only(self):
        link = self.make_link(self.boss, self.student)
        other = self.make_link(self.boss, self.boss)
        mixed = "/".join(link.split("/")[:3] + [other.split("/")[3]] + link.split("/")[4:])
        self.assertContains(self.client.get(mixed, follow=True), "already used")

    def test_teacher_cannot_reset_staff(self):
        from django.contrib.auth.models import Permission
        teacher = User.objects.create_user("teacher", is_staff=True)
        teacher.user_permissions.add(*Permission.objects.filter(
            codename__in=["change_user", "view_user"]))
        self.assertIsNotNone(self.make_link(teacher, self.student))
        self.assertIsNone(self.make_link(teacher, self.boss))

    def test_students_cannot_make_links(self):
        self.assertIsNone(self.make_link(self.student, self.boss))

    def test_reset_clears_the_login_lock(self):
        from axes.models import AccessAttempt
        for name in ("maria", "someone"):
            AccessAttempt.objects.create(username=name, ip_address="1.2.3.4",
                                         user_agent="x", failures_since_start=8)
        self.set_password(self.make_link(self.boss, self.student))
        self.assertEqual(list(AccessAttempt.objects.values_list("username", flat=True)),
                         ["someone"])

    def test_login_page_points_to_help(self):
        self.assertContains(self.client.get("/accounts/login/"), "/accounts/forgot/")
        self.assertContains(self.client.get("/accounts/forgot/"), "Ask your teacher")

    def test_admin_keeps_its_own_password_page(self):
        self.client.force_login(self.boss)
        self.assertContains(self.client.get("/admin/password_change/"), "site-name")


class TeacherBase(TestCase):
    """A school: an administrator, two teachers, three students."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from core.models import Teacher
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        override = self.settings(PROBLEM_ROOT=Path(folder.name), JUDGE_INLINE=False)
        override.enable()
        self.addCleanup(override.disable)
        self.admin = User.objects.create_superuser("panos", password="x")
        self.ann, self.bob = (User.objects.create_user(n, first_name=n.title())
                              for n in ("ann", "bob"))
        for user in (self.ann, self.bob):
            Teacher.objects.create(user=user, school="S")
        self.s1, self.s2, self.out = (User.objects.create_user(n, first_name=f"{n}-pupil")
                                      for n in ("s1", "s2", "out"))

    def as_(self, user):
        self.client.logout()
        if user is not None:
            self.client.force_login(user)
        return self.client

    def status(self, user, url, post=None):
        client = self.as_(user)
        return (client.get(url) if post is None else client.post(url, post)).status_code

    def task(self, owner, title="Square", tests=(("5", "25"), ("0", "0")), **fields):
        """Written through the real pages, as a teacher would."""
        client = self.as_(owner)
        page = client.post("/teacher/tasks/new/", {
            "title": title, "statement_el": "ΕΚΦΩΝΗΣΗ", "statement_en": "",
            "difficulty": "easy", "time_limit": "1", "memory_limit_mb": "256"})
        self.assertEqual(page.status_code, 302, getattr(page, "context", None)
                         and page.context["form"].errors)
        code = page.url.split("/")[3]
        self.save_tests(code, [("100", "min", tests)])
        Problem.objects.filter(code=code).update(**fields)
        return Problem.objects.get(code=code)

    def save_tests(self, code, groups):
        data = {"g_points": [], "g_mode": [], "t_group": [], "t_keep": [],
                "t_size": [], "t_input": [], "t_output": []}
        for index, (points, mode, tests) in enumerate(groups):
            data["g_points"].append(points)
            data["g_mode"].append(mode)
            for test in tests:
                text_in, text_out, keep, size = (*test, "", "0")[:4] if len(test) == 2 else test
                for key, value in (("t_group", index), ("t_keep", keep), ("t_size", size),
                                   ("t_input", text_in), ("t_output", text_out)):
                    data[key].append(value)
        return self.client.post(f"/teacher/tasks/{code}/tests/", data, follow=True)

    def classroom(self, teacher, *students, tasks=(), **fields):
        from core.class_views import new_join_code
        from core.models import ClassMember, Classroom, ClassTask
        room = Classroom.objects.create(name="Room", teacher=teacher,
                                        join_code=new_join_code(), **fields)
        for student in students:
            ClassMember.objects.create(classroom=room, student=student)
        for task in tasks:
            ClassTask.objects.create(classroom=room, problem=task)
        return room

    def submission(self, user, problem, score=100, **fields):
        fields.setdefault("judged_at", timezone.now())
        return Submission.objects.create(
            user=user, problem=problem, language="py3", source="SOURCE", score=score,
            max_score=100, verdict="AC" if score == 100 else "WA",
            status=Submission.Status.DONE, **fields)


class TaskEditorTests(TeacherBase):

    def files(self, problem):
        return {p.name: p.read_text() for p in (problem.package_dir / "tests").iterdir()}

    def test_written_task_is_private_and_gradeable(self):
        from judge import Problem as JudgeProblem
        task = self.task(self.ann, title="Άθροισμα ψηφίων")
        self.assertEqual((task.code, task.owner, task.is_public),
                         ("athroisma-psifion", self.ann, False))
        self.assertEqual(self.files(task), {"01.in": "5\n", "01.ans": "25\n",
                                            "02.in": "0\n", "02.ans": "0\n"})
        self.assertEqual((task.test_count, task.max_score), (2, 100))
        self.assertEqual(JudgeProblem(task.package_dir).sample_input(), "5\n")
        self.assertEqual(task.statements.get().body, "ΕΚΦΩΝΗΣΗ")

    def test_same_title_gets_another_code(self):
        self.assertEqual([self.task(self.ann).code, self.task(self.bob).code],
                         ["square", "square-2"])

    def test_title_without_letters(self):
        self.assertEqual(self.task(self.ann, title="???").code, "task")
        self.assertEqual(self.task(self.ann, title="New").code, "new-2")

    def test_groups_and_page_round_trip(self):
        task = self.task(self.ann)
        self.save_tests(task.code, [("40", "min", [("1", "1")]),
                                    ("60", "sum", [("2", "4"), ("3", "9")])])
        spec = __import__("json").loads((task.package_dir / "problem.json").read_text())
        self.assertEqual([(s["points"], s["aggregation"], s["tests"]) for s in spec["subtasks"]],
                         [(40, "min", ["01"]), (60, "sum", ["02", "03"])])
        page = self.client.get(f"/teacher/tasks/{task.code}/tests/")
        groups = page.context["groups"]
        self.assertEqual([[(t.input, t.output) for t in g.tests] for g in groups],
                         [[("1\n", "1\n")], [("2\n", "4\n"), ("3\n", "9\n")]])
        self.assertContains(page, 'name="t_group" value="1"', count=2)
        self.assertContains(page, 'value="40.0"')

    def test_mistakes_are_explained_and_nothing_is_lost(self):
        task = self.task(self.ann)
        before = self.files(task)
        for groups, message in [([("100", "min", [("TYPED", "")])], "must have an expected output"),
                                ([("abc", "min", [("TYPED", "1")])], "must be a number"),
                                ([("-5", "min", [("TYPED", "1")])], "must be a number"),
                                ([("nan", "min", [("TYPED", "1")])], "must be a number"),
                                ([("100", "min", [("", "")])], "Add at least one test")]:
            with self.subTest(groups=groups):
                page = self.save_tests(task.code, groups)
                self.assertContains(page, message)
                if groups[0][2][0][0]:
                    self.assertContains(page, "TYPED")
        self.assertEqual(self.files(task), before)

    def test_a_test_may_expect_no_output(self):
        """"Print a message if the numbers are equal": for 4 6, nothing."""
        task = self.task(self.ann)
        rows = [("5 5", "Equal"), ("4 6", ""), ("1 0", " \n"), ("7 7", "Equal")]
        page = self.save_tests(task.code, [("100", "sum", rows)])
        self.assertContains(page, "Tests with no expected output: 2")
        self.assertContains(page, "prints nothing would get 50 points")
        self.assertEqual([self.files(task)[f"0{i}.ans"] for i in (1, 2, 3, 4)],
                         ["Equal\n", "", "", "Equal\n"])
        page = self.save_tests(task.code, [("0", "min", rows[:1]), ("100", "min", rows[1:])])
        self.assertContains(page, "Tests with no expected output: 2")
        self.assertNotContains(page, "prints nothing would get")
        # A group of nothing but blanks is free even when all must pass.
        page = self.save_tests(task.code, [("70", "min", rows[:1]), ("30", "min", rows[1:3])])
        self.assertContains(page, "prints nothing would get 30 points")
        page = self.save_tests(task.code, [("100", "min", rows[:1] + rows[3:])])
        self.assertNotContains(page, "no expected output")

    def test_large_test_is_kept(self):
        task = self.task(self.ann)
        big = "7 " * 30000
        (task.package_dir / "tests" / "02.in").write_text(big)
        page = self.client.get(f"/teacher/tasks/{task.code}/tests/")
        self.assertNotContains(page, "7 7 7 7")
        self.assertContains(page, "kept as it is")
        self.save_tests(task.code, [("100", "min", [("", "", "02", "60002"), ("9", "81")])])
        files = self.files(task)
        self.assertEqual((files["01.in"], files["01.ans"], files["02.in"]), (big, "0\n", "9\n"))

    def test_kept_name_cannot_leave_the_folder(self):
        task = self.task(self.ann)
        secret = task.package_dir.parent / "secret.in"
        secret.write_text("SECRET")
        secret.with_suffix(".ans").write_text("SECRET")
        for name in ("../../secret", "..\\secret", ".hidden", "nothere"):
            page = self.save_tests(task.code, [("100", "min", [("", "", name, "50000")])])
            self.assertIn(page.status_code, (200, 404))
            self.assertNotIn("SECRET", str(self.files(task)))

    def test_shared_tests_are_not_damaged(self):
        import json
        task = self.task(self.ann)
        path = task.package_dir / "problem.json"
        spec = json.loads(path.read_text())
        spec["subtasks"] = [{"index": 1, "points": 40, "tests": ["01"]},
                            {"index": 2, "points": 60, "tests": ["01", "02"]}]
        path.write_text(json.dumps(spec))
        self.assertContains(self.client.get(f"/teacher/tasks/{task.code}/tests/"),
                            "more than one group")
        self.save_tests(task.code, [("100", "min", [("1", "1")])])
        self.assertEqual(json.loads(path.read_text())["subtasks"], spec["subtasks"])

    def test_editing_text_keeps_tests_and_code(self):
        task = self.task(self.ann)
        before = self.files(task)
        self.client.post(f"/teacher/tasks/{task.code}/edit/", {
            "title": "Renamed", "statement_el": "", "statement_en": "ENGLISH",
            "difficulty": "hard", "time_limit": "2.5", "memory_limit_mb": "128"})
        task.refresh_from_db()
        self.assertEqual((task.title, task.code, task.time_limit, task.difficulty),
                         ("Renamed", "square", 2.5, "hard"))
        self.assertEqual([s.body for s in task.statements.all()], ["ENGLISH"])
        self.assertEqual(self.files(task), before)
        from judge import Problem as JudgeProblem
        self.assertEqual(JudgeProblem(task.package_dir).spec["time_limit"], 2.5)

    def test_limits_for_teachers(self):
        self.as_(self.ann)
        page = self.client.post("/teacher/tasks/new/", {
            "title": "Slow", "time_limit": "600", "memory_limit_mb": "256"})
        self.assertEqual(page.status_code, 200)
        self.assertIn("time_limit", page.context["form"].errors)
        self.assertFalse(Problem.objects.exists())

    def test_publish_needs_statement_and_tests(self):
        self.as_(self.ann).post("/teacher/tasks/new/", {
            "title": "Empty", "time_limit": "1", "memory_limit_mb": "256"})
        act = lambda code, action: self.client.post(
            f"/teacher/tasks/{code}/action/", {"action": action}, follow=True)
        act("empty", "publish")
        self.assertFalse(Problem.objects.get(code="empty").is_public)
        task = self.task(self.ann)
        act(task.code, "publish")
        self.assertEqual(self.status(None, "/problems/square/"), 200)
        self.as_(self.ann)
        act(task.code, "unpublish")
        self.assertEqual(self.status(None, "/problems/square/"), 404)

    def test_delete_only_while_unused(self):
        task = self.task(self.ann)
        self.submission(self.s1, task)
        url = f"/teacher/tasks/{task.code}/action/"
        self.client.post(url, {"action": "delete"})
        self.assertTrue(Problem.objects.filter(pk=task.pk).exists())
        Submission.objects.all().delete()
        self.client.post(url, {"action": "delete"})
        self.assertFalse(Problem.objects.filter(pk=task.pk).exists())
        self.assertFalse(task.package_dir.exists())

    def test_changed_tests_can_be_regraded(self):
        task = self.task(self.ann)
        old = self.submission(self.s1, task, judged_at=timezone.now() - timedelta(hours=1))
        page = self.save_tests(task.code, [("100", "min", [("5", "26")])])
        self.assertContains(page, "Grade them again")
        self.client.post(f"/teacher/tasks/{task.code}/action/", {"action": "regrade"})
        old.refresh_from_db()
        self.assertEqual(old.status, Submission.Status.PENDING)

    def test_saving_same_tests_is_not_a_change(self):
        task = self.task(self.ann)
        Problem.objects.update(tests_changed_at=None)
        self.save_tests(task.code, [("100", "min", [("5", "25"), ("0", "0")])])
        task.refresh_from_db()
        self.assertIsNone(task.tests_changed_at)

    def test_task_without_tests_does_not_accept_submissions(self):
        self.as_(self.ann).post("/teacher/tasks/new/", {
            "title": "Empty", "time_limit": "1", "memory_limit_mb": "256"})
        page = self.client.post("/problems/empty/submit/", {"language": "py3", "source": "x"})
        self.assertContains(page, "no test data")
        self.assertFalse(Submission.objects.exists())

    # --- zip packages ---

    def zip(self, name="p.zip", extra=None, **spec):
        import io
        import json
        import zipfile
        data = io.BytesIO()
        body = {"code": "zipped", "title": "Zipped", "subtasks": [
            {"index": 1, "points": 100, "tests": ["01"]}], **spec}
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("problem.json", json.dumps(body))
            archive.writestr("tests/01.in", "1\n")
            archive.writestr("tests/01.ans", "1\n")
            for path, text in (extra or {}).items():
                archive.writestr(path, text)
        from django.core.files.uploadedfile import SimpleUploadedFile
        return SimpleUploadedFile(name, data.getvalue())

    def upload(self, archive, url="/teacher/tasks/upload/", **data):
        return self.client.post(url, {"archive": archive, **data}, follow=True)

    def test_upload(self):
        self.as_(self.ann)
        self.upload(self.zip())
        task = Problem.objects.get(code="zipped")
        self.assertEqual((task.owner, task.is_public), (self.ann, False))

    def test_upload_cannot_replace_anothers_task(self):
        self.as_(self.ann)
        self.upload(self.zip())
        for user in (self.bob, self.admin):
            self.as_(user)
            self.assertContains(self.upload(self.zip(title="STOLEN")), "already exists")
        task = Problem.objects.get(code="zipped")
        self.assertEqual((task.owner, task.title), (self.ann, "Zipped"))
        self.as_(self.bob)
        self.upload(self.zip(), code="mine")
        self.assertEqual(Problem.objects.get(code="mine").owner, self.bob)

    def test_own_task_can_be_replaced_from_its_page(self):
        task = self.task(self.ann)
        self.upload(self.zip(), url=f"/teacher/tasks/{task.code}/tests/")
        task.refresh_from_db()
        self.assertEqual((task.code, task.test_count, task.owner), ("square", 1, self.ann))
        self.assertFalse(Problem.objects.filter(code="zipped").exists())

    def test_hostile_packages(self):
        from django.conf import settings
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.as_(self.ann)
        bad = [self.zip(code="../../evil"), self.zip(code="a/b"), self.zip(code=["x"]),
               self.zip(tests_dir="../../../etc"), self.zip(time_limit=9999),
               self.zip(time_limit="fast"), self.zip(memory_limit_mb=999999),
               self.zip(checker={"type": "custom", "source": "../../../etc/passwd"}),
               self.zip(language_overrides={"py3": {"time_multiplier": 1000}}),
               self.zip(subtasks=[{"index": 1, "points": 1, "tests": ["../../x"]}]),
               self.zip(extra={"../../escaped.txt": "x"}),
               SimpleUploadedFile("x.zip", b"not a zip")]
        for number, archive in enumerate(bad):
            with self.subTest(number=number):
                self.assertContains(self.upload(archive), "not accepted")
        self.assertFalse(Problem.objects.exists())
        self.assertEqual(list(settings.PROBLEM_ROOT.iterdir()), [])


class PermissionTests(TeacherBase):
    """Who can open and change what. The heart of having many teachers."""

    def test_private_task(self):
        task = self.task(self.ann)
        page = "/problems/square/"
        for user, expected in [(self.ann, 200), (self.admin, 200), (self.bob, 404),
                               (self.s1, 404), (None, 404)]:
            self.assertEqual(self.status(user, page), expected, user)
        self.classroom(self.ann, self.s1, tasks=[task])
        for user, expected in [(self.s1, 200), (self.out, 404), (self.bob, 404)]:
            self.assertEqual(self.status(user, page), expected, user)
        self.as_(self.s1).post(page + "submit/", {"language": "py3", "source": "x"})
        self.as_(self.out).post(page + "submit/", {"language": "py3", "source": "x"})
        self.assertEqual([s.user for s in Submission.objects.all()], [self.s1])
        self.assertEqual(self.status(self.out, page + "run/", {"source": "x"}), 404)

    def test_private_task_is_not_listed(self):
        self.task(self.ann, title="HIDDENTITLE")
        for user in (self.bob, self.s1, None):
            self.assertNotContains(self.as_(user).get("/"), "HIDDENTITLE")

    def test_only_owner_and_admin_edit(self):
        task = self.task(self.ann, is_public=True)
        self.classroom(self.bob, self.s1, tasks=[task])
        base = f"/teacher/tasks/{task.code}/"
        for path in ("", "edit/", "tests/"):
            for user, expected in [(self.ann, 200), (self.admin, 200), (self.bob, 404),
                                   (self.s1, 404)]:
                self.assertEqual(self.status(user, base + path), expected, (path, user))
        for user in (self.bob, self.s1):
            for action in ("unpublish", "delete", "regrade"):
                self.assertEqual(self.status(user, base + "action/", {"action": action}), 404)
            self.save_tests(task.code, [("100", "min", [("x", "HACKED")])])
        self.assertTrue(Problem.objects.get(pk=task.pk).is_public)
        self.assertNotIn("HACKED", (task.package_dir / "tests" / "01.ans").read_text())

    def test_students_have_no_teacher_pages(self):
        room = self.classroom(self.ann, self.s1)
        for path in ("", "tasks/new/", "tasks/upload/", "classes/", "teachers/",
                     f"classes/{room.pk}/", f"classes/{room.pk}/tasks/",
                     f"classes/{room.pk}/results.xlsx"):
            self.assertEqual(self.status(self.s1, "/teacher/" + path), 404, path)
            self.assertEqual(self.status(None, "/teacher/" + path), 302, path)
        self.assertNotContains(self.as_(self.s1).get("/"), 'href="/teacher/"')
        self.assertContains(self.as_(self.ann).get("/"), 'href="/teacher/"')
        self.assertEqual(self.status(self.ann, "/admin/"), 302)
        self.assertEqual(self.status(self.ann, "/teacher/teachers/"), 404)

    def test_submission_visibility(self):
        task, other = self.task(self.ann, is_public=True), self.task(self.ann, title="Other",
                                                                     is_public=True)
        room = self.classroom(self.ann, self.s1, tasks=[task])
        seen = self.submission(self.s1, task)
        elsewhere = self.submission(self.s1, other)
        stranger = self.submission(self.out, task)
        for submission, allowed in [(seen, {self.ann, self.s1, self.admin}),
                                    (elsewhere, {self.s1, self.admin}),
                                    (stranger, {self.out, self.admin})]:
            for user in (self.ann, self.bob, self.s1, self.s2, self.out, self.admin):
                self.assertEqual(self.status(user, submission.get_absolute_url()),
                                 200 if user in allowed else 404, (submission.pk, user))
        self.assertNotContains(self.as_(self.ann).get("/submissions/"),
                               f'href="{seen.get_absolute_url()}"')
        room.members.all().delete()
        self.assertEqual(self.status(self.ann, seen.get_absolute_url()), 404)

    def test_teacher_waits_for_a_contest_to_end(self):
        task = self.task(self.ann)
        self.classroom(self.ann, self.s1, tasks=[task])
        now = timezone.now()
        contest = Contest.objects.create(name="C", slug="c", start_time=now - timedelta(hours=1),
                                         end_time=now + timedelta(hours=1))
        submission = self.submission(self.s1, task, score=73.25, contest=contest)
        room_page = f"/teacher/classes/{self.ann.classrooms.get().pk}/"
        self.assertEqual(self.status(self.ann, submission.get_absolute_url()), 404)
        self.assertNotContains(self.as_(self.ann).get(room_page), "73.")
        Contest.objects.update(end_time=now - timedelta(minutes=1))
        self.assertEqual(self.status(self.ann, submission.get_absolute_url()), 200)
        self.assertContains(self.as_(self.ann).get(room_page), "73.3")

    def test_expected_answers_only_for_the_task_owner(self):
        from core.models import SubmissionSubtask, SubmissionTest
        task = self.task(self.ann, is_public=True)
        submission = self.submission(self.s1, task, score=0)
        subtask = SubmissionSubtask.objects.create(submission=submission, index=1, points=100)
        SubmissionTest.objects.create(subtask=subtask, name="02", verdict="WA",
                                      message="token 1: expected 'HIDDEN', got '1'")
        self.classroom(self.ann, self.s1, tasks=[task])
        self.classroom(self.bob, self.s1, tasks=[task])
        self.assertContains(self.as_(self.ann).get(submission.get_absolute_url()), "HIDDEN")
        page = self.as_(self.bob).get(submission.get_absolute_url())
        self.assertContains(page, "SOURCE")
        self.assertNotContains(page, "HIDDEN")

    def test_class_pages_are_the_teachers_own(self):
        task = self.task(self.ann)
        room = self.classroom(self.ann, self.s1, tasks=[task])
        base = f"/teacher/classes/{room.pk}/"
        for path in ("", "tasks/", "results.xlsx"):
            for user, expected in [(self.ann, 200), (self.admin, 200), (self.bob, 404)]:
                self.assertEqual(self.status(user, base + path), expected, (path, user))
        for action in ("rename", "new_code", "archive", "remove_student", "toggle_join"):
            self.assertEqual(self.status(self.bob, base + "action/",
                                         {"action": action, "id": self.s1.pk, "name": "X"}), 404)
        self.assertEqual(room.members.count(), 1)

    def test_class_cannot_take_anothers_private_task(self):
        from core.models import ClassTask
        private, public = self.task(self.ann), self.task(self.ann, title="Pub", is_public=True)
        room = self.classroom(self.bob)
        url = f"/teacher/classes/{room.pk}/tasks/"
        page = self.as_(self.bob).get(url)
        self.assertEqual([p.code for p in page.context["page"]], ["pub"])
        self.client.post(url, {"action": "add", "problem": [private.pk, public.pk, "x", "-1"]})
        self.assertEqual([t.problem for t in ClassTask.objects.all()], [public])
        # Unpublished later: this class keeps it, and can still open it.
        Problem.objects.update(is_public=False)
        self.assertEqual(self.status(self.bob, "/problems/pub/"), 200)

    def test_former_teacher_loses_everything_but_the_account(self):
        task = self.task(self.ann)
        room = self.classroom(self.ann, self.s1, tasks=[task])
        self.as_(self.admin).post("/teacher/teachers/", {
            "action": "demote", "id": self.ann.teacher.pk})
        self.ann = User.objects.get(pk=self.ann.pk)
        for url in ("/teacher/", f"/teacher/classes/{room.pk}/", "/problems/square/"):
            self.assertEqual(self.status(self.ann, url), 404)
        self.assertEqual(self.status(self.s1, "/problems/square/"), 200)
        # The administrator hands the class and the task over.
        room.teacher = task.owner = self.bob
        room.save()
        task.save()
        self.assertEqual(self.status(self.bob, f"/teacher/classes/{room.pk}/"), 200)
        self.assertEqual(self.status(self.bob, "/teacher/tasks/square/"), 200)


class InviteTests(TeacherBase):

    def invite(self, name="Maria Ioannou"):
        import re
        page = self.as_(self.admin).post("/teacher/teachers/", {
            "action": "invite", "name": name, "school": "Lyceum A"})
        self.client.logout()
        return re.search(r'value="http://testserver(/teacher/invite/[^"]+)"',
                         page.content.decode())[1]

    SIGNUP = {"username": "maria", "first_name": "Maria Ioannou",
              "password1": "Long-pass-778", "password2": "Long-pass-778"}

    def test_new_teacher(self):
        from core.models import Teacher, TeacherInvite
        link = self.invite()
        self.assertNotIn(link.split("/")[-2], str(list(TeacherInvite.objects.values())))
        for _i in range(3):                     # mail scanners open links
            self.assertContains(self.client.get(link), "Maria Ioannou")
        page = self.client.post(link, self.SIGNUP, follow=True)
        self.assertContains(page, "You now have a teacher account")
        teacher = Teacher.objects.get(user__username="maria")
        self.assertEqual((teacher.school, teacher.user.is_staff), ("Lyceum A", False))
        self.assertEqual(self.client.get("/teacher/").status_code, 200)

    def test_link_works_once(self):
        link = self.invite()
        self.client.post(link, self.SIGNUP)
        self.assertEqual(self.status(None, link), 404)
        self.assertEqual(self.status(self.s1, link, {}), 404)
        self.assertFalse(hasattr(User.objects.get(pk=self.s1.pk), "teacher"))

    def test_bad_password_does_not_use_it_up(self):
        link = self.invite()
        self.client.post(link, {**self.SIGNUP, "password2": "other"})
        self.assertFalse(User.objects.filter(username="maria").exists())
        self.assertEqual(self.client.get(link).status_code, 200)

    def test_existing_student_is_upgraded(self):
        link = self.invite()
        page = self.as_(self.s1).get(link)
        self.assertContains(page, "<strong>s1</strong>")
        self.assertFalse(hasattr(User.objects.get(pk=self.s1.pk), "teacher"))
        self.client.post(link)
        self.assertTrue(hasattr(User.objects.get(pk=self.s1.pk), "teacher"))

    def test_expired_cancelled_and_invented(self):
        from core.models import TeacherInvite
        link = self.invite()
        TeacherInvite.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.client.post(link, self.SIGNUP).status_code, 404)
        link = self.invite()
        self.as_(self.admin).post("/teacher/teachers/", {
            "action": "cancel", "id": TeacherInvite.objects.latest("pk").pk})
        self.assertEqual(self.status(None, link), 404)
        self.assertEqual(self.status(None, "/teacher/invite/whatever/"), 404)

    def test_a_teacher_does_not_use_up_someone_elses(self):
        link = self.invite()
        self.as_(self.bob).post(link)
        self.assertEqual(self.status(None, link), 200)

    def test_only_superusers_invite(self):
        from core.models import TeacherInvite
        helper = User.objects.create_user("helper", is_staff=True)
        for user in (self.ann, self.s1, helper):
            self.assertEqual(self.status(user, "/teacher/teachers/", {
                "action": "invite", "name": "X"}), 404)
        self.assertFalse(TeacherInvite.objects.exists())


class ClassTests(TeacherBase):

    def test_create_and_join(self):
        from core.models import Classroom
        self.as_(self.ann).post("/teacher/classes/", {"name": "B4"})
        room = Classroom.objects.get()
        typed = f" {room.join_code[:3].lower()}-{room.join_code[3:].lower()} "
        for _i in range(2):                     # joining twice is harmless
            page = self.as_(self.s1).post("/classes/", {"code": typed}, follow=True)
            self.assertContains(page, "You are in the class B4")
        self.assertEqual(room.members.count(), 1)
        self.assertContains(self.client.get("/classes/"), "B4")
        self.assertEqual(self.status(self.s2, f"/classes/{room.pk}/"), 404)

    def test_name_is_asked_once(self):
        room = self.classroom(self.ann)
        nameless = User.objects.create_user("yuta")
        self.as_(nameless).post("/classes/", {"code": room.join_code})
        self.assertEqual(room.members.count(), 0)
        self.client.post("/classes/", {"code": room.join_code, "full_name": "Yuta O."})
        nameless.refresh_from_db()
        self.assertEqual((room.members.count(), nameless.first_name), (1, "Yuta O."))
        self.client.post("/classes/", {"code": self.classroom(self.bob).join_code,
                                       "full_name": "Changed"})
        nameless.refresh_from_db()
        self.assertEqual(nameless.first_name, "Yuta O.")

    def test_closed_old_archived_and_empty_codes(self):
        room = self.classroom(self.ann)
        action = f"/teacher/classes/{room.pk}/action/"
        old = room.join_code
        self.as_(self.ann).post(action, {"action": "new_code"})
        room.refresh_from_db()
        self.assertNotEqual(room.join_code, old)
        self.client.post(action, {"action": "toggle_join"})
        for code in (old, room.join_code, "", "------"):
            self.as_(self.s1).post("/classes/", {"code": code})
        self.as_(self.ann).post(action, {"action": "toggle_join"})
        self.client.post(action, {"action": "archive"})
        self.as_(self.s1).post("/classes/", {"code": room.join_code})
        self.assertEqual(room.members.count(), 0)

    def table(self, room):
        page = self.as_(self.ann).get(f"/teacher/classes/{room.pk}/")
        return {r.username: [c.score for c in r.cells] + [r.solved, r.total]
                for r in page.context["rows"]}, page

    def test_results_table(self):
        a, b = self.task(self.ann), self.task(self.ann, title="Second")
        room = self.classroom(self.ann, self.s1, self.s2, tasks=[a, b])
        for score in (30, 100, 60):
            self.submission(self.s1, a, score)
        self.submission(self.s1, b, 40)
        self.submission(self.out, a, 100)
        table, page = self.table(room)
        self.assertEqual(table, {"s1": [100, 40, 1, 140], "s2": [None, None, 0, 0]})
        best = Submission.objects.get(user=self.s1, problem=a, score=100)
        self.assertContains(page, best.get_absolute_url())
        self.assertNotContains(page, "out-pupil")

    def test_deadline(self):
        from core.models import ClassTask
        task = self.task(self.ann)
        room = self.classroom(self.ann, self.s1, self.s2, tasks=[task])
        url = f"/teacher/classes/{room.pk}/tasks/"
        self.as_(self.ann).post(url, {"action": "due", "id": room.tasks.get().pk,
                                      "due": "2026-03-01T10:00"})
        due = ClassTask.objects.get().due_at
        self.assertEqual(timezone.localtime(due).strftime("%H:%M"), "10:00")
        self.assertContains(self.client.get(url), 'value="2026-03-01T10:00"')
        self.submission(self.s1, task, 100, created_at=due - timedelta(minutes=1))
        self.submission(self.s1, task, 100, created_at=due + timedelta(minutes=1))
        self.submission(self.s2, task, 50, created_at=due - timedelta(minutes=1))
        self.submission(self.s2, task, 100, created_at=due + timedelta(minutes=1))
        _table, page = self.table(room)
        self.assertEqual([r.cells[0].late for r in page.context["rows"]], [False, True])
        self.client.post(url, {"action": "due", "id": room.tasks.get().pk, "due": ""})
        self.assertIsNone(ClassTask.objects.get().due_at)

    def test_students_see_only_themselves(self):
        task = self.task(self.ann)
        room = self.classroom(self.ann, self.s1, self.s2, tasks=[task])
        self.submission(self.s2, task, 62.5)
        page = self.as_(self.s1).get(f"/classes/{room.pk}/")
        self.assertContains(page, "Square")
        for hidden in ("62.5", "s2-pupil", f">{room.join_code}<"):
            self.assertNotContains(page, hidden)

    def test_leaving_and_removing(self):
        room = self.classroom(self.ann, self.s1, self.s2)
        self.as_(self.s1).post(f"/classes/{room.pk}/", {"action": "leave"})
        self.as_(self.ann).post(f"/teacher/classes/{room.pk}/action/", {
            "action": "remove_student", "id": self.s2.pk})
        self.assertEqual(room.members.count(), 0)
        self.assertEqual(User.objects.filter(username__in=("s1", "s2")).count(), 2)

    def test_excel(self):
        import io
        from openpyxl import load_workbook
        task = self.task(self.ann)
        User.objects.filter(pk=self.s1.pk).update(first_name='=HYPERLINK("http://x")')
        room = self.classroom(self.ann, self.s1, self.s2, tasks=[task])
        self.submission(self.s1, task, 80)
        data = self.as_(self.ann).get(f"/teacher/classes/{room.pk}/results.xlsx").content
        sheet = load_workbook(io.BytesIO(data)).active
        rows = [[c.value for c in row] for row in sheet.iter_rows()]
        self.assertEqual(rows[0], ["Full name", "Username", "Square", "Solved", "Total"])
        self.assertEqual(rows[1], ['=HYPERLINK("http://x")', "s1", 80, 0, 80])
        self.assertEqual(sheet["A2"].data_type, "s")       # text, not a formula
        self.assertEqual(rows[2], ["s2-pupil", "s2", None, 0, 0])

    def test_library_filters(self):
        from core.models import Tag
        easy = self.task(self.ann, title="Loop one", is_public=True)
        easy.tags.add(Tag.objects.get(slug="loops"))
        self.task(self.ann, title="Hard one", is_public=True, difficulty="hard")
        self.task(self.bob, title="Mine")
        room = self.classroom(self.bob)
        self.as_(self.bob)
        for query, expected in [("", 3), ("q=loop", 1), ("tag=loops", 1), ("level=hard", 1),
                                ("mine=1", 1), ("level=bogus", 3), ("q=zzz", 0)]:
            page = self.client.get(f"/teacher/classes/{room.pk}/tasks/?{query}")
            self.assertEqual(len(page.context["page"]), expected, query)

    def test_account_with_a_class_cannot_vanish_with_it(self):
        from django.db.models import ProtectedError
        self.classroom(self.ann, self.s1)
        with self.assertRaises(ProtectedError):
            self.ann.delete()


class TeacherGuideTests(TestCase):

    def test_guide_names_the_real_buttons(self):
        """The guide must not mention a button the site doesn't have."""
        import re
        from pathlib import Path
        from django.utils import translation
        folder = Path(__file__).parent / "templates"
        sources = "".join(p.read_text() for p in folder.rglob("*.html") if "guide" not in p.name)
        english = set(re.findall(r'translate "([^"]+)"', sources))
        for language in ("en", "el"):
            with translation.override(language):
                labels = {translation.gettext(t) for t in english}
            self.client.cookies["django_language"] = language
            page = self.client.get("/teacher/guide/").content.decode()
            press = "Press" if language == "en" else "Πατήστε"
            self.assertIn(press, page)
            for button in re.findall(rf"(?i){press} <strong>([^<]+)</strong>", page):
                self.assertIn(button, labels)
            for path in re.findall(r"<strong>([^<]+→[^<]+)</strong>", page):
                for part in path.split(" → "):
                    self.assertIn(part, labels)


class FooterTests(TestCase):

    def test_same_footer_in_both_languages(self):
        for language in ("en", "el"):
            self.client.cookies["django_language"] = language
            for url in ("/", "/accounts/login/", "/teacher/guide/"):
                page = self.client.get(url)
                for text in (f"© {timezone.localdate().year}", "Ολυμπιάδα Πληροφορικής",
                             "Cyprus Olympiad in Informatics",
                             'href="https://www.coinformatics.org"',
                             'href="mailto:coinformatics@gmail.com"'):
                    self.assertContains(page, text, count=1)


class DraftTests(TeacherBase):
    """Unsent code is kept, comes back, and is nobody else's."""

    def setUp(self):
        super().setUp()
        self.problem = self.task(self.ann, is_public=True)
        self.url = "/problems/square/draft/"

    def save(self, source, user=None, url=None, language="py3"):
        return self.as_(user or self.s1).post(url or self.url,
                                              {"language": language, "source": source})

    def editor(self, user=None, url="/problems/square/"):
        return self.as_(user or self.s1).get(url).context["form"]

    def test_comes_back_with_its_language(self):
        self.assertTrue(self.save("MY DRAFT").json()["saved"])
        self.save("MY DRAFT 2")
        form = self.editor()
        self.assertEqual((form["source"].value(), form["language"].value()),
                         ("MY DRAFT 2", "py3"))
        self.assertContains(self.client.get("/problems/square/"), "submitted yet")
        for other in (self.s2, self.ann, self.admin):
            self.assertFalse(self.editor(other)["source"].value())

    def test_submitting_removes_it(self):
        from core.models import Draft
        self.save("CODE")
        self.client.post("/problems/square/submit/", {"language": "py3", "source": "CODE"})
        self.assertFalse(Draft.objects.exists())
        self.save("CODE\n")                     # a late save of the same code
        self.assertFalse(Draft.objects.exists())
        self.save("CODE, improved")
        self.assertEqual(self.editor()["source"].value(), "CODE, improved")

    def test_refused_submission_keeps_it(self):
        from core.models import Draft
        self.save("CODE")
        with self.settings(SUBMIT_COOLDOWN_SECONDS=60):
            self.submission(self.s1, self.problem)
            page = self.client.post("/problems/square/submit/",
                                    {"language": "py3", "source": "NEWER"})
        self.assertContains(page, 'data-unsaved="1"')
        self.assertEqual(Draft.objects.get().source, "CODE")

    def test_empty_or_untouched_skeleton_is_not_a_draft(self):
        from core.forms import LANGUAGE_TEMPLATES
        from core.models import Draft
        for source in ("", "  \n", LANGUAGE_TEMPLATES["cpp17"].replace("\n", "\r\n")):
            self.save("SOMETHING")
            self.assertFalse(self.save(source).json()["saved"])
            self.assertFalse(Draft.objects.exists())

    def test_earlier_submission_wins_when_asked_for(self):
        earlier = self.submission(self.s1, self.problem)
        self.save("DRAFT")
        self.assertEqual(self.editor(url=f"/problems/square/?from={earlier.pk}")["source"].value(),
                         "SOURCE")

    def test_limits_and_access(self):
        from core.models import Draft
        with self.settings(MAX_SOURCE_BYTES=10):
            self.assertEqual(self.save("x" * 11).status_code, 400)
        self.assertEqual(self.save("x", language="cobol").status_code, 400)
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.post(self.url, {"source": "x"}).status_code, 302)
        Problem.objects.update(is_public=False)
        self.assertEqual(self.save("x").status_code, 404)
        self.assertFalse(Draft.objects.exists())

    def test_contest_seal(self):
        Problem.objects.update(is_public=False)
        now = timezone.now()
        contest = Contest.objects.create(name="C", slug="c", is_listed=True,
                                         start_time=now + timedelta(hours=1),
                                         end_time=now + timedelta(hours=2))
        ContestProblem.objects.create(contest=contest, problem=self.problem, label="A")
        Participation.objects.create(contest=contest, user=self.s1)
        url = "/contests/c/A/draft/"
        self.assertEqual(self.save("x", url=url).status_code, 404)
        Contest.objects.update(start_time=now - timedelta(hours=1))
        self.assertTrue(self.save("IN CONTEST", url=url).json()["saved"])
        self.assertEqual(self.editor(url="/contests/c/A/")["source"].value(), "IN CONTEST")
        self.assertEqual(self.save("x", user=self.s2, url=url).status_code, 404)


class GreekTitleTests(TeacherBase):

    def get(self, user, url, language):
        client = self.as_(user)
        client.cookies["django_language"] = language
        return client.get(url)

    def create(self, **titles):
        self.as_(self.ann).post("/teacher/tasks/new/", {
            "statement_el": "x", "time_limit": "1", "memory_limit_mb": "256", **titles})
        return Problem.objects.latest("pk")

    def test_shown_in_the_visitors_language(self):
        task = self.task(self.ann, is_public=True)
        Problem.objects.update(title="EnglishName", title_el="ΕλληνικόΌνομα")
        room = self.classroom(self.ann, self.s1, tasks=[task])
        submission = self.submission(self.s1, task)
        for user, url in [(self.s1, "/"), (self.s1, "/problems/square/"),
                          (self.s1, submission.get_absolute_url()),
                          (self.s1, f"/classes/{room.pk}/"),
                          (self.ann, f"/teacher/classes/{room.pk}/"),
                          (self.ann, f"/teacher/classes/{room.pk}/tasks/"),
                          (self.ann, "/teacher/"), (self.ann, "/teacher/tasks/square/")]:
            with self.subTest(url=url):
                greek, english = self.get(user, url, "el"), self.get(user, url, "en")
                self.assertContains(greek, "ΕλληνικόΌνομα")
                self.assertNotContains(greek, "EnglishName")
                self.assertContains(english, "EnglishName")
                self.assertNotContains(english, "ΕλληνικόΌνομα")

    def test_teacher_form(self):
        from core import authoring
        for given, stored, code in [
                ({"title": "Ελλ", "title_en": "Eng"}, ("Eng", "Ελλ"), "ell"),
                ({"title": "Μόνο", "title_en": ""}, ("Μόνο", "Μόνο"), "mono"),
                ({"title": "", "title_en": "Only"}, ("Only", ""), "only")]:
            task = self.create(**given)
            self.assertEqual((task.title, task.title_el, task.code), (*stored, code))
            self.assertEqual(authoring.read_spec(task)["title_el"], stored[1])
            page = self.client.get(f"/teacher/tasks/{task.code}/edit/").context["form"]
            self.assertEqual((page["title"].value() or "", page["title_en"].value() or ""),
                             (given["title"], given["title_en"]))
        before = Problem.objects.count()
        self.create(title="", title_en="")
        self.assertEqual(Problem.objects.count(), before)

    def test_import(self):
        from core.packages import import_package
        from django.conf import settings
        source = settings.REPO_ROOT / "problems" / "lift"
        problem, _w, _n = import_package(source)
        self.assertEqual((problem.title, problem.title_el, problem.difficulty),
                         ("The lift", "Ο ανελκυστήρας", "easy"))
        # A package without them leaves what was typed on the site.
        import json
        import shutil
        copy = settings.PROBLEM_ROOT.parent / f"{settings.PROBLEM_ROOT.name}-copy"
        shutil.copytree(source, copy)
        self.addCleanup(shutil.rmtree, copy)
        spec = json.loads((copy / "problem.json").read_text())
        del spec["title_el"], spec["difficulty"]
        (copy / "problem.json").write_text(json.dumps(spec))
        problem, _w, _n = import_package(copy)
        self.assertEqual((problem.title_el, problem.difficulty), ("Ο ανελκυστήρας", "easy"))

    def test_every_topic_has_a_bundled_problem(self):
        import json
        from core.models import Tag
        from django.conf import settings
        used = {tag for p in (settings.REPO_ROOT / "problems").glob("*/problem.json")
                for tag in json.loads(p.read_text())["tags"]}
        self.assertEqual(used, set(Tag.objects.values_list("slug", flat=True)))

    def test_adding_the_bundled_problems(self):
        from django.core.management import call_command
        call_command("addstarters", stdout=StringIO())
        self.assertEqual(Problem.objects.filter(is_public=True, owner=self.admin).count(), 11)
        Problem.objects.filter(code="lift").update(
            title="Mine", title_el="", is_public=False, owner=self.ann)
        call_command("addstarters", stdout=StringIO())
        kept = Problem.objects.get(code="lift")
        self.assertEqual((kept.title, kept.title_el, kept.is_public, kept.owner),
                         ("Mine", "Ο ανελκυστήρας", False, self.ann))


class AuditTests(TeacherBase):
    """Faults found by walking through the site as each kind of user."""

    def change_in_admin(self, task, **changes):
        url = f"/admin/core/problem/{task.pk}/change/"
        form = self.as_(self.admin).get(url).context["adminform"].form
        data = {name: form[name].value() for name in form.fields}
        data["tags"] = [tag.pk for tag in task.tags.all()]
        data.update(changes, **{"statements-TOTAL_FORMS": "0", "statements-INITIAL_FORMS": "0"})
        data = {k: v for k, v in data.items() if v not in (None, False)}
        page = self.client.post(url, data)
        self.assertEqual(page.status_code, 302, getattr(page, "context", None)
                         and page.context["adminform"].form.errors)
        task.refresh_from_db()

    def contest(self, start, end, **fields):
        now = timezone.now()
        contest = Contest.objects.create(name="C", slug="c", start_time=now + timedelta(hours=start),
                                         end_time=now + timedelta(hours=end), **fields)
        ContestProblem.objects.create(contest=contest, problem=self.task(self.ann), label="A")
        return contest

    def test_two_hundred_tests_fit_in_the_form(self):
        from django.conf import settings
        task = self.task(self.ann)
        self.save_tests(task.code, [("100", "min", [(str(n), "1") for n in range(200)])])
        task.refresh_from_db()
        self.assertEqual(task.test_count, 200)
        self.assertGreater(settings.DATA_UPLOAD_MAX_MEMORY_SIZE, 200 * 3 * 20_000)

    def test_zero_bytes(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.db import DataError
        from core.middleware import NulByteMiddleware
        from core.models import Draft
        self.task(self.ann, is_public=True)
        page = self.as_(self.s1).post("/problems/square/submit/", {
            "language": "py3", "source": "", "upload": SimpleUploadedFile("a.py", b"print(1)\0")})
        self.assertContains(page, "not a source file")
        self.client.post("/problems/square/draft/", {"language": "py3", "source": "print(1)\0"})
        self.assertEqual(Draft.objects.get().source, "print(1)")
        handle = NulByteMiddleware(None).process_exception
        self.assertEqual(handle(None, DataError("text cannot contain NUL")).status_code, 400)
        self.assertIsNone(handle(None, DataError("something else")))

    def test_raised_limit_does_not_block_the_teacher(self):
        task = self.task(self.ann)
        self.change_in_admin(task, time_limit="15")
        self.as_(self.ann)
        self.save_tests(task.code, [("100", "min", [("1", "1")])])
        task.refresh_from_db()
        self.assertEqual((task.test_count, task.time_limit), (1, 15))

    def test_tags_chosen_in_the_admin_survive_new_tests(self):
        from core import authoring
        from core.models import Tag
        task, tag = self.task(self.ann), Tag.objects.get(slug="sorting")
        self.change_in_admin(task, tags=[tag.pk])
        self.assertEqual(authoring.read_spec(task)["tags"], ["sorting"])
        self.as_(self.ann)
        self.save_tests(task.code, [("100", "min", [("1", "1")])])
        self.assertEqual(list(task.tags.all()), [tag])

    def test_admin_changes_offer_a_regrade(self):
        task = self.task(self.ann)
        Problem.objects.update(tests_changed_at=None)
        self.change_in_admin(task, title="Only the title")
        self.assertIsNone(task.tests_changed_at)
        self.change_in_admin(task, time_limit="2")
        self.assertIsNotNone(task.tests_changed_at)
        Problem.objects.update(tests_changed_at=None)
        self.client.post(f"/admin/core/problem/{task.pk}/subtasks/", {
            "subtasks-TOTAL_FORMS": 1, "subtasks-INITIAL_FORMS": 1,
            "subtasks-0-original_index": 1, "subtasks-0-index": 1,
            "subtasks-0-points": 50, "subtasks-0-aggregation": "min"})
        task.refresh_from_db()
        self.assertEqual(task.max_score, 50)
        self.assertIsNotNone(task.tests_changed_at)

    def test_deleting_in_the_admin_removes_the_files(self):
        one, two = self.task(self.ann), self.task(self.ann, title="Cube")
        folders = one.package_dir, two.package_dir
        self.as_(self.admin).post(f"/admin/core/problem/{one.pk}/delete/", {"post": "yes"})
        self.client.post("/admin/core/problem/", {
            "action": "delete_selected", "_selected_action": two.pk, "post": "yes"})
        self.assertFalse(Problem.objects.exists())
        self.assertFalse(any(folder.exists() for folder in folders))

    def test_codes_that_are_pages(self):
        from core.packages import PackageError, _check_code
        for code in ("new", "Upload"):
            with self.assertRaises(PackageError):
                _check_code(code)
        _check_code("newton")

    def test_unlisted_contest(self):
        self.contest(-1, 1)
        self.assertNotContains(self.as_(self.s1).get("/contests/"), "/contests/c/")
        self.assertContains(self.client.get("/contests/c/"), "once you are registered")
        self.client.post("/contests/c/register/")
        self.assertContains(self.client.get("/contests/c/"), "/contests/c/A/")
        Contest.objects.update(open_registration=False)
        self.assertEqual(self.status(self.s1, "/contests/c/"), 200)
        self.assertEqual(self.status(self.s2, "/contests/c/"), 404)
        Contest.objects.update(is_listed=True)
        page = self.as_(self.s2).get("/contests/c/")
        self.assertContains(page, "by invitation")
        self.assertNotContains(page, "/register/\"")

    def test_page_counts_down_to_the_start(self):
        self.contest(1, 2, is_listed=True)
        for url in ("/contests/c/", "/contests/c/A/"):
            self.assertContains(self.as_(self.s1).get(url), 'id="to-start"')
        Contest.objects.update(start_time=timezone.now() - timedelta(hours=1))
        for url in ("/contests/c/", "/contests/c/A/"):
            self.assertNotContains(self.client.get(url), 'id="to-start"')

    def test_statement_follows_the_language_of_the_site(self):
        from core.models import Statement
        task = self.task(self.ann, is_public=True)
        Statement.objects.create(problem=task, language="en", body="STATEMENT")

        def shown(language, query=""):
            self.client.cookies["django_language"] = language
            return self.client.get("/problems/square/" + query).context["statement"].language
        self.assertEqual([shown("en"), shown("el")], ["en", "el"])
        # An explicit choice lasts until the language of the site changes.
        self.assertEqual([shown("el", "?lang=en"), shown("el"), shown("en")], ["en", "en", "en"])
        self.assertEqual([shown("en", "?lang=el"), shown("en"), shown("el")], ["el", "el", "el"])
        Statement.objects.filter(language="en").delete()
        self.assertEqual(shown("en"), "el")

    def test_back_to_the_page_after_signing_in(self):
        self.task(self.ann, is_public=True)
        self.client.logout()
        self.assertContains(self.client.get("/problems/square/"), "/accounts/login/?next=/problems/square/")
        self.assertContains(self.client.get("/accounts/login/?next=/classes/"),
                            "/accounts/register/?next=/classes/")
        new = {"username": "fresh", "password1": "Zx9-rehearse", "password2": "Zx9-rehearse"}
        page = self.client.post("/accounts/register/", {**new, "next": "/classes/"})
        self.assertEqual(page.url, "/classes/")
        self.client.logout()
        page = self.client.post("/accounts/register/", {
            **new, "username": "fresh2", "next": "https://evil.example/"})
        self.assertEqual(page.url, "/")

    def test_error_pages(self):
        from django.template.loader import render_to_string
        from django.test import Client
        for user in (None, self.s1):
            client = self.as_(user)
            client.cookies["django_language"] = "el"
            page = client.get("/nothing/")
            self.assertEqual(page.status_code, 404)
            self.assertIn("σελίδα", page.content.decode())
        page = Client(enforce_csrf_checks=True).post("/accounts/login/", {"username": "x"})
        self.assertContains(page, "expired", status_code=403)
        self.assertIn("Something went wrong", render_to_string("500.html"))


PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40
PDF = b"%PDF-1.4\n" + b"0" * 40


def upload(name, data):
    from django.core.files.uploadedfile import SimpleUploadedFile
    return SimpleUploadedFile(name, data)


def zipped(files, **options):
    import io
    import zipfile
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return upload("a.zip", data.getvalue())


class PictureAndPdfTests(TeacherBase):

    def setUp(self):
        super().setUp()
        import tempfile
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        override = self.settings(MEDIA_ROOT=folder.name)
        override.enable()
        self.addCleanup(override.disable)

    def edit(self, task, user=None, **fields):
        return self.as_(user or self.ann).post(f"/teacher/tasks/{task.code}/edit/", {
            "title": "Square", "statement_el": "ΕΚΦΩΝΗΣΗ", "time_limit": "1",
            "memory_limit_mb": "256", **fields}, follow=True)

    def messages(self, page):
        return " ".join(str(m) for m in page.context["messages"])

    def test_picture_is_stored_shown_and_as_private_as_the_task(self):
        task = self.task(self.ann)
        page = self.edit(task, statement_el="![](lock.png)", pictures=[upload("lock.png", PNG)])
        self.assertEqual(self.messages(page), "Saved.")
        address = "/problems/square/images/lock.png"
        self.assertContains(self.client.get("/problems/square/"), f'src="{address}"')
        self.assertEqual([self.status(u, address) for u in
                          (self.ann, self.admin, self.bob, self.s1, None)],
                         [200, 200, 404, 404, 404])
        self.classroom(self.ann, self.s1, tasks=[task])
        self.assertEqual(self.status(self.s1, address), 200)
        response = self.as_(self.ann).get(address)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertEqual(b"".join(response.streaming_content), PNG)
        # It survives new tests, a new zip and a new code.
        self.save_tests("square", [("100", "min", [("1", "1")])])
        self.client.post("/teacher/tasks/square/tests/", {"archive": zipped({
            "problem.json": '{"code": "x"}', "tests/01.in": "1", "tests/01.ans": "1"})})
        self.assertEqual(self.client.get(address).status_code, 200)
        self.assertEqual(self.client.get("/problems/square/images/..%2fproblem.json").status_code, 404)

    def test_picture_in_a_contest(self):
        task = self.task(self.ann)
        self.edit(task, statement_el="![](a.png)", pictures=[upload("a.png", PNG)])
        now = timezone.now()
        contest = Contest.objects.create(name="C", slug="c", is_listed=True,
                                         start_time=now + timedelta(hours=1),
                                         end_time=now + timedelta(hours=2))
        ContestProblem.objects.create(contest=contest, problem=task, label="A")
        Participation.objects.create(contest=contest, user=self.s1)
        address = "/problems/square/images/a.png"
        self.assertEqual(self.status(self.s1, address), 404)
        Contest.objects.update(start_time=now - timedelta(hours=1))
        self.assertEqual([self.status(u, address) for u in (self.s1, self.s2)], [200, 404])

    def test_what_is_not_a_picture(self):
        from core import pictures
        task = self.task(self.ann)
        page = self.edit(task, pictures=[upload("a.png", b"<svg onload=alert(1)>"),
                                         upload("big.png", PNG + b"0" * pictures.MAX_BYTES),
                                         upload("Κλειδαριά 1.PNG", PNG)])
        self.assertIn("a.png is not", self.messages(page))
        self.assertIn("big.png is too large", self.messages(page))
        self.assertEqual(pictures.names(task), ["kleidaria-1.png"])
        page = self.edit(task, statement_el="![](gone.png)", drop_picture=["kleidaria-1.png"])
        self.assertIn("gone.png", self.messages(page))
        self.assertEqual(pictures.names(task), [])

    def test_only_own_pictures_get_an_address(self):
        from core.rendering import render_statement
        html = render_statement("![](a.png) ![](https://x.org/a.png) ![](images/b.png) ![](../c.png)",
                                "md", "/P/")
        for expected in ('src="/P/a.png"', 'src="https://x.org/a.png"', 'src="/P/b.png"', 'src="../c.png"'):
            self.assertIn(expected, html)

    def test_pdf_statement(self):
        from core.teacher_views import STATEMENT_TEMPLATE
        page = self.as_(self.ann).post("/teacher/tasks/new/", {
            "title": "Έγγραφο", "statement_el": STATEMENT_TEMPLATE["el"].replace("\n", "\r\n"),
            "time_limit": "1", "memory_limit_mb": "256", "pdf_el": upload("Εκφώνηση.pdf", PDF)})
        task = Problem.objects.get()
        self.assertRedirects(page, f"/teacher/tasks/{task.code}/tests/")
        statement = task.statements.get()
        self.assertEqual((statement.body, statement.language), ("", "el"))
        address = f"/problems/{task.code}/statement/el.pdf"
        response = self.client.get(address)
        self.assertEqual(response["X-Frame-Options"], "SAMEORIGIN")
        self.assertEqual(b"".join(response.streaming_content), PDF)
        self.assertEqual([self.status(u, address) for u in (self.bob, self.s1)], [404, 404])
        # Replace it, keep it, delete it.
        path = statement.pdf.path
        self.edit(task, statement_el="", pdf_el=upload("b.pdf", PDF + b"NEW"))
        self.edit(task, statement_el="TEXT")
        statement.refresh_from_db()
        self.assertTrue(statement.pdf.read().endswith(b"NEW"))
        statement.pdf.close()
        self.edit(task, statement_el="TEXT", drop_pdf_el="1")
        statement.refresh_from_db()
        self.assertFalse(statement.pdf)
        import os
        self.assertFalse(os.path.exists(path))

    def test_false_pdf(self):
        task = self.task(self.ann)
        page = self.edit(task, pdf_en=upload("a.pdf", b"MZ not a pdf"), pictures=[upload("a.png", PNG)])
        self.assertContains(page, "not a PDF")
        self.assertIn("add the pictures again", self.messages(page))
        self.assertFalse(task.statements.filter(language="en").exists())


class TestZipTests(TeacherBase):

    def send(self, task, files):
        return self.as_(self.ann).post(f"/teacher/tasks/{task.code}/tests/",
                                       {"archive": zipped(files)}, follow=True)

    def stored(self, task):
        from core import authoring
        return [(t.input, t.output) for g in authoring.load_groups(task) for t in g.tests]

    def test_known_layouts(self):
        task = self.task(self.ann)
        want = [("a\n", "1"), ("b", "2"), ("c", "3")]
        for files in (
            {"input/input00.txt": "a\r\n", "output/output00.txt": "1", "input/input2.txt": "b",
             "output/output2.txt": "2", "input/input10.txt": "c", "output/output10.txt": "3",
             "__MACOSX/input/._input00.txt": "junk"},
            {"01.in": "a\n", "01.ans": "1", "02.in": "b", "02.out": "2", "03.in": "c", "03.ans": "3"},
            {"t/input/1.txt": "a\n", "t/output/1.txt": "1", "t/input/2.txt": "b",
             "t/output/2.txt": "2", "t/input/3.txt": "c", "t/output/3.txt": "3"}):
            with self.subTest(files=list(files)):
                self.save_tests("square", [("100", "min", [("old", "old")])])
                page = self.send(task, files)
                self.assertContains(page, "held 3 tests")
                self.assertEqual(self.stored(task), want)
        task.refresh_from_db()
        self.assertEqual((task.title, task.test_count, task.max_score), ("Square", 3, 100))

    def test_bad_ones_change_nothing(self):
        task = self.task(self.ann)
        before = self.stored(task)
        for files, why in (({"01.in": "a"}, "without a partner"), ({"readme.txt": "a"}, "no tests"),
                           ({}, "no tests")):
            self.assertContains(self.send(task, files), why)
        page = self.client.post("/teacher/tasks/square/tests/", {"archive": upload("a.zip", b"x")})
        self.assertContains(page, "not a zip")
        self.assertEqual(self.stored(task), before)


class ManyTasksTests(TeacherBase):

    def make(self, count, **fields):
        Problem.objects.bulk_create([Problem(code=f"t{n:03d}", title=f"Task {n:03d}", test_count=1,
                                             **fields) for n in range(count)])

    def codes(self, page):
        return [p.code for p in page.context["page"]]

    def test_fifteen_to_a_page_everywhere(self):
        self.make(40, is_public=True, owner=self.ann)
        room = self.classroom(self.ann)
        for user, url in ((None, "/"), (self.ann, "/teacher/"),
                          (self.ann, f"/teacher/classes/{room.pk}/tasks/")):
            with self.subTest(url=url):
                client, seen = self.as_(user), []
                for number in (1, 2, 3):
                    seen.append(self.codes(client.get(url, {"page": number})))
                self.assertEqual([len(s) for s in seen], [15, 15, 10])
                self.assertEqual(len(set(sum(seen, []))), 40)
                self.assertEqual(self.codes(client.get(url, {"page": "junk"})), seen[0])
                self.assertContains(client.get(url), "1-15 of 40")

    def test_search(self):
        self.make(20, is_public=True)
        Problem.objects.filter(code="t007").update(title="Lock", title_el="Η Μεγάλη Κλειδαριά")
        Problem.objects.filter(code="t008").update(title_el="Κλειδαριά", is_public=False)
        client = self.as_(self.s1)
        for query in ("κλειδαρια", "ΚΛΕΙΔΑΡΙΆ μεγαλη", "lock", "T007"):
            self.assertEqual(self.codes(client.get("/", {"q": query})), ["t007"], query)
        self.assertContains(client.get("/", {"q": "nothing"}), "No problems match")
        page = client.get("/", {"q": "task", "page": 2})
        self.assertContains(page, "?q=task&amp;page=1")
        Problem.objects.filter(code="t001").update(difficulty="hard")
        self.assertEqual(self.codes(client.get("/", {"level": "hard"})), ["t001"])

    def package(self, code, **extra):
        import json
        return {"problem.json": json.dumps({"code": code, "title": code, "tags": ["loops"], **extra}),
                "tests/01.in": "1", "tests/01.ans": "1", "statement.el.md": "![](a.png)",
                "images/a.png": PNG}

    def test_bulk_import(self):
        files = {}
        for code in ("one", "square"):
            files |= {f"all/{code}/{k}": v for k, v in self.package(code).items()}
        files |= {"all/bad/problem.json": "{", "all/two.zip": zipped(self.package("two")).read(),
                  "all/three/problem.json": '{"code": "three"}'}
        self.task(self.ann)
        for user in (self.ann, self.s1, None):
            self.assertNotEqual(self.status(user, "/teacher/tasks/bulk/"), 200)
        page = self.as_(self.admin).post("/teacher/tasks/bulk/", {"archive": zipped(files)})
        self.assertEqual(page.context["counts"], {"added": 2, "skipped": 1, "failed": 2})
        for code in ("one", "two"):
            problem = Problem.objects.get(code=code)
            self.assertEqual((problem.is_public, problem.owner, problem.test_count,
                              [t.slug for t in problem.tags.all()]),
                             (False, self.admin, 1, ["loops"]))
            self.assertEqual(self.client.get(f"/problems/{code}/images/a.png").status_code, 200)
        self.assertEqual(Problem.objects.get(code="square").owner, self.ann)
        page = self.client.post("/teacher/tasks/bulk/", {"archive": upload("a.zip", b"x")})
        self.assertContains(page, "not a zip")

    def test_bulk_import_from_the_command_line(self):
        import tempfile
        from pathlib import Path
        from django.core.management import call_command
        with tempfile.TemporaryDirectory() as folder:
            for name, data in self.package("one").items():
                path = Path(folder) / "one" / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data.encode() if isinstance(data, str) else data)
            out = StringIO()
            call_command("importmany", folder, stdout=out)
            call_command("importmany", folder, stdout=out)
        self.assertIn("1 added", out.getvalue())
        self.assertIn("1 skipped", out.getvalue())
        self.assertEqual(Problem.objects.get().owner, self.admin)

    def test_bad_picture_in_a_package(self):
        from core.packages import PackageError, _validate
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            for name, data in (self.package("one") | {"images/x.svg": "<svg/>"}).items():
                path = Path(folder) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data.encode() if isinstance(data, str) else data)
            with self.assertRaisesRegex(PackageError, "x.svg"):
                _validate(Path(folder))

    def test_no_template_comment_reaches_the_page(self):
        """{# #} works on one line only; over two lines it is printed."""
        import re
        from pathlib import Path
        for path in (Path(__file__).parent / "templates").rglob("*.html"):
            for comment in re.findall(r"\{#.*", path.read_text()):
                self.assertIn("#}", comment, path)


class StartingCodeTests(TestCase):

    def test_python_starts_blank(self):
        from core.forms import LANGUAGE_TEMPLATES
        self.assertEqual(LANGUAGE_TEMPLATES["py3"], "")
        self.assertIn("int main()", LANGUAGE_TEMPLATES["cpp17"])


class ChapterTests(TeacherBase):
    """Class and book chapter: dropdowns, filters, packages."""

    def choose(self, task, *rows, **more):
        self.client.force_login(self.ann)
        return self.client.post(f"/teacher/tasks/{task.code}/edit/", {
            "title": "Square", "statement_el": "x", "time_limit": "1", "memory_limit_mb": "256",
            "grade": [g for g, _c in rows], "chapter": [c for _g, c in rows], **more})

    def spec(self, task):
        import json
        return json.loads((task.package_dir / "problem.json").read_text())

    def test_curriculum(self):
        from core import curriculum
        self.assertEqual(list(curriculum.GRADES), ["c-gym", "a-lyk", "b-lyk", "c-lyk"])
        for good, found in (("b-lyk:7.1.3", ("b-lyk", "7.1.3")), ("B-LYK:\u03927.1.3", ("b-lyk", "7.1.3")),
                            ("b-lyk:B7.1.3", ("b-lyk", "7.1.3")), ("c-lyk", ("c-lyk", ""))):
            self.assertEqual(curriculum.parse(good), found)
        for bad in ("", "d-lyk", "b-lyk:7.7", "c-gym:9", None, 7, ["b-lyk"], "b-lyk:7.1.3.1"):
            self.assertIsNone(curriculum.parse(bad))
        self.assertEqual(curriculum.chapter_label("c-lyk", "7.6"),
                         "\u03937.6 Αλγόριθμοι Ταξινόμησης (Sorting Algorithms)")

    def test_choose_change_and_clear(self):
        task = self.task(self.ann)
        for rows, places in (([("b-lyk", "b-lyk:7.1.3")], ["b-lyk:7.1.3"]),
                             ([("c-lyk", "c-lyk:7.6"), ("a-lyk", "a-lyk:7.4"), ("", "")],
                              ["a-lyk:7.4", "c-lyk:7.6"]),
                             ([("a-lyk", "")], ["a-lyk"]),
                             ([("a-lyk", ""), ("a-lyk", "a-lyk:7.5")], ["a-lyk:7.5"]),
                             ([("a-lyk", "b-lyk:7.1.3")], ["a-lyk"]),      # no JavaScript
                             ([("", "b-lyk:7.1.3")], []), ([("x", "<b>")], []), ([("", "")], [])):
            with self.subTest(rows=rows):
                self.assertEqual(self.choose(task, *rows).status_code, 302)
                task = Problem.objects.get(pk=task.pk)
                self.assertEqual(task.places, places)
                self.assertEqual(self.spec(task)["chapters"], places)

    def test_choice_survives_a_mistake_and_other_edits(self):
        task = self.task(self.ann)
        page = self.choose(task, ("b-lyk", "b-lyk:7.1.3"), title="")
        self.assertContains(page, 'value="b-lyk:7.1.3" selected')
        self.choose(task, ("b-lyk", "b-lyk:7.1.3"))
        self.save_tests(task.code, [("100", "min", [("1", "1")])])
        self.assertEqual(Problem.objects.get(pk=task.pk).places, ["b-lyk:7.1.3"])
        self.assertEqual(self.spec(task)["chapters"], ["b-lyk:7.1.3"])
        page = self.client.get(f"/teacher/tasks/{task.code}/edit/")
        self.assertContains(page, 'value="b-lyk:7.1.3" selected')

    def test_filters(self):
        one, two, three = (self.task(self.ann, title=t, is_public=True) for t in ("One", "Two", "Three"))
        one.set_places(["b-lyk:7.1.3", "a-lyk:7.4"])
        two.set_places(["b-lyk:7.1.4"])
        hidden = self.task(self.bob, title="Hidden")
        hidden.set_places(["c-lyk:7.9"])
        room = self.classroom(self.ann)
        for url, user in (("/", None), (f"/teacher/classes/{room.pk}/tasks/", self.ann)):
            self.client.logout()
            if user:
                self.client.force_login(user)
            for query, titles in (("", {"One", "Two", "Three"}), ("grade=b-lyk", {"One", "Two"}),
                                  ("grade=b-lyk&chapter=b-lyk:7.1.3", {"One"}),
                                  ("grade=a-lyk&chapter=b-lyk:7.1.3", {"One"}),
                                  ("chapter=b-lyk:7.1.4", {"Two"}), ("grade=c-lyk", set()),
                                  ("grade=nope&chapter=%00", {"One", "Two", "Three"}),
                                  ("grade=b-lyk&q=two", {"Two"})):
                with self.subTest(url=url, query=query):
                    page = self.client.get(f"{url}?{query}")
                    self.assertEqual({p.title for p in page.context["page"]}, titles)
                    self.assertNotContains(page, "c-lyk:7.9")
        self.assertContains(self.client.get("/"), "b-lyk:7.1.4")
        self.assertNotContains(self.client.get("/"), "b-lyk:7.1.5")

    def test_packages(self):
        import json, tempfile
        from pathlib import Path
        from core.packages import import_package
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "tests/01.in").write_text("1\n")
            (root / "tests/01.ans").write_text("1\n")

            def load(**more):
                (root / "problem.json").write_text(json.dumps({"code": "ch", "title": "Ch", **more}))
                problem, warnings, _ = import_package(root)
                return Problem.objects.get(pk=problem.pk), warnings
            problem, warnings = load(chapters=["b-lyk:\u03927.1.3", "b-lyk:99", 5])
            self.assertEqual(problem.places, ["b-lyk:7.1.3"])
            self.assertIn("b-lyk:99, 5", warnings[0])
            Problem.objects.update(tests_changed_at=None)
            problem, warnings = load(chapters=["c-lyk"])
            self.assertEqual((problem.places, warnings), (["c-lyk"], []))
            self.assertIsNone(problem.tests_changed_at)      # nothing to grade again
            self.assertEqual(load()[0].places, ["c-lyk"])
            self.assertEqual(len(load(chapters="c-lyk")[1]), 1)

    def test_setchapters_command(self):
        from io import StringIO
        from django.core.management import CommandError, call_command
        one, two = self.task(self.ann, title="One"), self.task(self.ann, title="Two")
        two.set_places(["c-lyk"])
        out = StringIO()
        call_command("setchapters", f"{one.code}=b-lyk:7.1.3,a-lyk:7.4", f"{two.code}=a-lyk",
                     "nothere=a-lyk", stdout=out)
        self.assertIn("filed: 1", out.getvalue())
        self.assertEqual(Problem.objects.get(pk=one.pk).places, ["a-lyk:7.4", "b-lyk:7.1.3"])
        self.assertEqual(Problem.objects.get(pk=two.pk).places, ["c-lyk"])
        self.assertEqual(self.spec(one)["chapters"], ["a-lyk:7.4", "b-lyk:7.1.3"])
        with self.assertRaises(CommandError):
            call_command("setchapters", f"{one.code}=b-lyk:8")


class ModelSolutionTests(TeacherBase):
    """The teacher's own solution, run on every test."""

    GOOD, BAD = "print(int(input()) ** 2)", "print(int(input()) * 5)"

    def setUp(self):
        super().setUp()
        inline = self.settings(JUDGE_INLINE=True)
        inline.enable()
        self.addCleanup(inline.disable)

    def add(self, task, source, language="py3", **more):
        return self.client.post(f"/teacher/tasks/{task.code}/action/", {
            "action": "solution", "language": language, "source": source, **more}, follow=True)

    def home(self, task):
        return self.client.get(f"/teacher/tasks/{task.code}/")

    def test_right_then_wrong_then_tests_change(self):
        task = self.task(self.ann)                     # 5 -> 25, 0 -> 0
        self.assertEqual(self.home(task).context["model"]["state"], "none")
        page = self.add(task, self.GOOD)
        self.assertContains(page, "passes every test")
        page = self.add(task, self.BAD)
        self.assertContains(page, "passes every test")  # 5*5 and 0*5: the tests are weak
        page = self.save_tests(task.code, [("100", "min", [("5", "25"), ("3", "9")])])
        self.assertEqual(page.context["model"]["state"], "bad")
        self.assertContains(page, "It fails 1 of 2 tests")
        self.assertContains(page, "expected &#x27;9&#x27;, got &#x27;15&#x27;")
        page = self.add(task, self.GOOD)
        self.assertEqual(page.context["model"]["state"], "good")
        # A wrong expected answer is found as soon as it is saved.
        page = self.save_tests(task.code, [("100", "min", [("5", "25"), ("3", "6")])])
        self.assertEqual(page.context["model"]["state"], "bad")

    def test_same_solution_is_not_kept_twice(self):
        task = self.task(self.ann)
        self.add(task, self.GOOD)
        self.add(task, self.GOOD + "\n")
        self.assertEqual(Submission.objects.count(), 1)

    def test_accepted_solution_is_picked_up(self):
        task = self.task(self.ann)
        for user, verdict in ((self.s1, "AC"), (self.bob, "AC"), (self.ann, "WA")):
            self.submission(user, task, score=100 if verdict == "AC" else 0)
        self.assertEqual(self.home(task).context["model"]["state"], "none")
        mine = self.submission(self.ann, task)
        self.assertEqual(self.home(task).context["model"]["solution"], mine)
        mine.delete()
        self.assertEqual(self.home(task).context["model"]["state"], "none")

    def test_waiting_and_compile_error(self):
        task = self.task(self.ann)
        with self.settings(JUDGE_INLINE=False):
            page = self.add(task, self.GOOD)
            self.assertEqual(page.context["model"]["state"], "waiting")
            self.assertContains(page, "/status/")
        page = self.add(task, "int main( {", language="cpp17")
        self.assertEqual(page.context["model"]["state"], "bad")
        self.assertContains(page, "error")
        self.assertContains(self.add(task, "   "), "Paste some code")

    def test_publishing_without_one_warns_but_works(self):
        task = self.task(self.ann)
        self.assertContains(self.home(task), "Publish anyway?")
        page = self.client.post(f"/teacher/tasks/{task.code}/action/", {"action": "publish"}, follow=True)
        self.assertContains(page, "No solution has passed all its tests yet")
        self.assertTrue(Problem.objects.get(pk=task.pk).is_public)
        self.add(task, self.GOOD)
        self.client.post(f"/teacher/tasks/{task.code}/action/", {"action": "unpublish"})
        self.assertNotContains(self.home(task), "Publish anyway?")

    def test_who_may_see_it(self):
        task = self.task(self.ann, is_public=True)
        self.classroom(self.bob, self.s1, tasks=[task])
        self.as_(self.admin)
        self.add(task, self.GOOD)
        url = Submission.objects.get().get_absolute_url()
        for user, status in ((self.admin, 200), (self.ann, 200), (self.bob, 404), (self.s1, 404)):
            with self.subTest(user=user.username):
                self.as_(user)
                self.assertEqual(self.client.get(url).status_code, status)
                self.assertEqual(self.client.get(url + "status/").status_code, status)
        for user in (self.bob, self.s1):
            self.as_(user)
            self.assertEqual(self.add(task, self.BAD).status_code, 404)
            self.assertNotContains(self.client.get("/submissions/"), url)
            self.assertNotContains(self.client.get(f"/problems/{task.code}/"), "int(input())")

    def test_it_does_not_block_deleting(self):
        task = self.task(self.ann)
        self.as_(self.admin)
        self.add(task, self.GOOD)
        self.as_(self.ann)
        self.assertTrue(self.home(task).context["can_delete"])
        self.client.post(f"/teacher/tasks/{task.code}/action/", {"action": "delete"})
        self.assertFalse(Problem.objects.exists() or Submission.objects.exists())

    def test_packages(self):
        zip_, upload = TaskEditorTests.zip, TaskEditorTests.upload
        self.as_(self.ann)
        page = upload(self, zip_(self, extra={"solution.py": "print(input())"}))
        self.assertEqual(page.context["model"]["state"], "good")
        for name, text in (("solution.py", "\0"), ("solution.py", "  "), ("solution.txt", "x"),
                           ("solutions/", ""), ("solution.py", b"\xff\xfe\x00")):
            page = upload(self, zip_(self, code=f"c{abs(hash((name, text)))}", extra={name: text}))
            self.assertEqual(page.context["model"]["state"], "none")

    def test_bulk_import_adds_missing_solutions_only(self):
        import json
        from django.core.files.uploadedfile import SimpleUploadedFile
        task = self.task(self.ann)
        before = (task.title, task.test_count)

        def bulk(source):
            self.as_(self.admin)
            data = zipped({"square/problem.json": json.dumps({"code": "square", "title": "STOLEN"}),
                           "square/solution.py": source})
            data = data if isinstance(data, bytes) else data.read() if hasattr(data, "read") else data
            archive = SimpleUploadedFile("b.zip", data) if isinstance(data, bytes) else data
            return self.client.post("/teacher/tasks/bulk/", {"archive": archive})
        self.assertContains(bulk(self.GOOD), "only its model solution was added")
        self.assertContains(bulk(self.BAD), "already exists")
        task.refresh_from_db()
        self.assertEqual((task.title, task.test_count), before)
        self.assertEqual(task.owner, self.ann)
        self.assertEqual(task.model_solution.source, self.GOOD)


class WordingTests(TestCase):
    def test_tab_titles(self):
        self.assertContains(self.client.get("/"), "<title>judge</title>")
        self.assertContains(self.client.get("/contests/"), "<title>Contests | judge</title>")

    def test_no_long_dashes_or_raised_points(self):
        from django.conf import settings
        places = [*settings.BASE_DIR.glob("core/templates/**/*.html"),
                  settings.BASE_DIR / "locale/el/LC_MESSAGES/django.po"]
        for path in places:
            with self.subTest(path=path.name):
                self.assertNotRegex(path.read_text(encoding="utf-8"), "[\u2013\u2014\u00b7\u0387]")
