"""Middleware that makes Bangla the default front-end language.

Django's LocaleMiddleware prefers the browser's Accept-Language header over
LANGUAGE_CODE, so a first-time visitor with an English browser got the English
site even though LANGUAGE_CODE is "bn". This middleware runs right after
LocaleMiddleware and restores Bangla whenever the visitor has never chosen a
language, i.e. the language cookie is absent. The EN|BN toggle still wins,
because Django 5.2's set_language stores the choice in that cookie.
"""

from django.conf import settings
from django.utils import translation
from django.utils.deprecation import MiddlewareMixin


class BanglaDefaultMiddleware(MiddlewareMixin):
    def process_request(self, request):
        if settings.LANGUAGE_COOKIE_NAME not in request.COOKIES:
            translation.activate(settings.LANGUAGE_CODE)
            request.LANGUAGE_CODE = settings.LANGUAGE_CODE
        return None
