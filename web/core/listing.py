"""Search and pages for the long lists of problems."""

from __future__ import annotations

from django.core.paginator import Paginator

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


def page_of(request, items):
    page = Paginator(items, PER_PAGE).get_page(request.GET.get("page"))
    page.numbers = page.paginator.get_elided_page_range(page.number, on_each_side=1, on_ends=1)
    return page
