from django.core.management.base import BaseCommand, CommandError

from core import authoring, curriculum
from core.models import Problem


class Command(BaseCommand):
    help = ("File problems under a class and chapter, e.g. lineup=c-lyk:7.6,a-lyk. "
            "Problems that are already filed somewhere are left alone.")

    def add_arguments(self, parser):
        parser.add_argument("places", nargs="+", metavar="code=place[,place...]")

    def handle(self, *args, places, **options):
        wanted = {}
        for item in places:
            code, _equals, listed = item.partition("=")
            wanted[code] = listed.split(",")
            bad = [p for p in wanted[code] if curriculum.parse(p) is None]
            if bad:
                raise CommandError(f"{code}: no such class or chapter: {', '.join(bad)}")
        done = 0
        for code, listed in wanted.items():
            problem = Problem.objects.filter(code=code).first()
            if problem is None:
                self.stdout.write(f"{code}: no such problem, skipped")
            elif problem.placements.exists():
                self.stdout.write(f"{code}: already filed, left as it is")
            else:
                problem.set_places(listed)
                if problem.package_exists:
                    authoring.save_settings(problem)
                done += 1
        self.stdout.write(f"filed: {done}")
