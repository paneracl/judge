"""Interface language selection.

Django's own LocaleMiddleware falls back to the browser's Accept-Language
header, so a Greek phone would get the Greek interface unasked. The site is
English by default and switches only when the student picks a language in
the top bar (Django's set_language view, which stores it in a cookie).
"""

from django.conf import settings
from django.db import DataError
from django.http import HttpResponseBadRequest
from django.utils import translation


class CookieLocaleMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.available = {code for code, _ in settings.LANGUAGES}

    def __call__(self, request):
        chosen = request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME)
        language = chosen if chosen in self.available else settings.LANGUAGE_CODE
        translation.activate(language)
        request.LANGUAGE_CODE = language
        response = self.get_response(request)
        response.headers.setdefault("Content-Language", language)
        return response


class NulByteMiddleware:
    """PostgreSQL cannot store a zero byte. Nobody types one, but bots send
    them, and the answer should be "bad request", not a crash."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if isinstance(exception, DataError) and "NUL" in str(exception):
            return HttpResponseBadRequest("Bad request")
        return None
