"""Add the practice problems that come with the site.

    python3 manage.py addstarters

Only adds what is missing. A problem that is already installed keeps its
tests, text and visibility; just an empty Greek title or difficulty is filled.
"""

import json

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand

from core.models import Problem
from core.packages import import_package


class Command(BaseCommand):
    help = "Add the bundled practice problems that are not installed yet."

    def handle(self, *args, **options):
        owner = User.objects.filter(is_superuser=True, is_active=True).order_by("pk").first()
        for spec_file in sorted((settings.REPO_ROOT / "problems").glob("*/problem.json")):
            spec = json.loads(spec_file.read_text(encoding="utf-8"))
            problem = Problem.objects.filter(code=spec["code"]).first()
            if problem is None:
                problem, _warnings, _notes = import_package(spec_file.parent)
                problem.is_public, problem.owner = True, owner
                problem.save(update_fields=["is_public", "owner"])
                self.stdout.write(f"added    {problem.code}: {problem.test_count} tests")
                continue
            blank = [f for f in ("title_el", "difficulty") if not getattr(problem, f)]
            for field in blank:
                setattr(problem, field, spec.get(field, ""))
            problem.save(update_fields=blank) if blank else None
            self.stdout.write(f"kept     {problem.code}{': filled ' + ', '.join(blank) if blank else ''}")
