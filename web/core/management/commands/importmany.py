"""Import many problem packages from the command line, all private.

    python3 manage.py importmany /path/to/folder-or.zip
"""

from collections import Counter

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError

from core.packages import PackageError, import_many


class Command(BaseCommand):
    help = "Import every problem package in a folder or zip, as private problems."

    def add_arguments(self, parser):
        parser.add_argument("path")
        parser.add_argument("--owner", help="username; the first superuser if left out")

    def handle(self, *args, **options):
        users = User.objects.filter(is_active=True).order_by("pk")
        owner = (users.filter(username=options["owner"]) if options["owner"]
                 else users.filter(is_superuser=True)).first()
        if owner is None:
            raise CommandError("no such user")
        try:
            report = import_many(options["path"], owner)
        except (PackageError, OSError) as exc:
            raise CommandError(str(exc)) from exc
        for entry in report:
            notes = f"  ({'; '.join(entry['notes'])})" if entry["notes"] else ""
            self.stdout.write(f"{entry['status']:8} {entry['name']}{notes}")
        self.stdout.write(", ".join(f"{n} {s}" for s, n in Counter(
            e["status"] for e in report).items()))
