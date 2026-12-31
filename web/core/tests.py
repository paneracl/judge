"""
Scoreboard tests.

These check arithmetic, not rendering. Penalty maths is exactly the kind of
thing that looks right, ships, and is discovered to be wrong by a student who
came second.

    python3 manage.py test core
"""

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
        self.problem = Problem.objects.create(code="cap", title="Cap",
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
        self.assertNotIn("grid", page)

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
