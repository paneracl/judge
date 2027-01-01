"""Search and pages for the long lists of problems."""

from __future__ import annotations

from django.core.paginator import Paginator
from django.db.models import Q

from . import curriculum
from .pictures import fold

PER_PAGE = 15


def search(problems, query: str):
    """Problems whose title or code contains every word of the query.

    Compared here and not in the database, because neither SQLite nor a plain
    PostgreSQL finds "Κλειδαριά" when somebody types "κλειδαρια".
    """
    words = fold(query[:80]).split()
    if not words:
        return problems
    found = [pk for pk, *texts in problems.order_by().values_list("pk", "code", "title", "title_el")
             if all(word in fold(" ".join(texts)) for word in words)]
    return problems.filter(pk__in=found)


def by_chapter(problems, data, *, offered=None):
    """Filter by ?grade=b-lyk&chapter=b-lyk:7.1.3. Returns (problems, context).

    Only classes and chapters that one of `offered` (or `problems`) is filed
    under are offered, as with the topics.
    """
    from .models import Placement
    everything = problems if offered is None else offered
    used = set(Placement.objects.filter(problem__in=everything.order_by().values("pk"))
               .values_list("place", flat=True))
    grade = data.get("grade", "") if data.get("grade") in curriculum.GRADES else ""
    place = curriculum.parse(data.get("chapter", ""))
    # A chapter of another class is left over from before the class was changed.
    chapter = curriculum.join(*place) if place and place[1] and grade in ("", place[0]) else ""
    if chapter:
        grade = place[0]
        problems = problems.filter(placements__place=chapter)
    elif grade:
        problems = problems.filter(pk__in=Placement.objects.filter(
            Q(place=grade) | Q(place__startswith=f"{grade}:")).values("problem"))
    return problems, {"grade": grade, "chapter": chapter,
                      "grades": curriculum.choices(used | {grade, chapter} - {""})}


def page_of(request, items):
    page = Paginator(items, PER_PAGE).get_page(request.GET.get("page"))
    page.numbers = page.paginator.get_elided_page_range(page.number, on_each_side=1, on_ends=1)
    return page
