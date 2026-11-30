from pathlib import Path

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from apps.notices.models import Notice
from tests.helpers import ScholarshipTestCase


class LanguageToggleTests(ScholarshipTestCase):
    def test_toggle_switches_homepage_language_and_persists(self):
        page = self.client.get(reverse("public:home"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "প্রচ্ছদ")
        self.assertContains(page, 'action="/i18n/setlang/"')
        response = self.client.post(
            reverse("set_language"),
            {"language": "en", "next": "/"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Home")
        self.assertNotContains(response, "প্রচ্ছদ")
        # The choice persists on the next request (language cookie).
        page = self.client.get(reverse("public:home"))
        self.assertContains(page, "Home")
        self.assertNotContains(page, "প্রচ্ছদ")
        self.client.post(reverse("set_language"), {"language": "bn", "next": "/"})
        page = self.client.get(reverse("public:home"))
        self.assertContains(page, "প্রচ্ছদ")

    def set_branding(self, **values):
        branding = self.session.branding
        for key, value in values.items():
            setattr(branding, key, value)
        branding.save()
        return branding

    def test_blank_english_falls_back_to_bangla(self):
        self.set_branding(
            name_bn="কান্ট্রি গ্রুপ স্কলারশিপ",
            name_en="",
            description_bn="বাংলা বিবরণ",
            description_en="",
        )
        Notice.objects.create(
            scholarship_session=self.session,
            title_bn="বাংলা নোটিশ",
            title_en="",
            slug="bangla-notice",
            content_bn="বিস্তারিত",
            status=Notice.Status.PUBLISHED,
            published_at=timezone.now(),
        )
        self.client.post(reverse("set_language"), {"language": "en", "next": "/"})
        page = self.client.get(reverse("public:home"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "বাংলা বিবরণ")
        self.assertContains(page, "বাংলা নোটিশ")

    def test_english_browser_still_gets_bangla_by_default(self):
        # A first-time visitor whose browser prefers English must still get
        # Bangla until they use the toggle (no language cookie set yet).
        page = self.client.get(
            reverse("public:home"), HTTP_ACCEPT_LANGUAGE="en-us,en;q=0.9"
        )
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'lang="bn"')
        self.assertContains(page, "প্রচ্ছদ")

    def test_toggle_choice_beats_browser_language(self):
        self.client.post(reverse("set_language"), {"language": "en", "next": "/"})
        page = self.client.get(
            reverse("public:home"), HTTP_ACCEPT_LANGUAGE="en-us,en;q=0.9"
        )
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Home")
        self.assertNotContains(page, "প্রচ্ছদ")

    def test_filled_english_is_shown_in_english(self):
        self.set_branding(
            name_bn="কান্ট্রি গ্রুপ স্কলারশিপ",
            name_en="Country Group Scholarship",
            description_bn="বাংলা বিবরণ",
            description_en="English description",
        )
        self.client.post(reverse("set_language"), {"language": "en", "next": "/"})
        page = self.client.get(reverse("public:home"))
        self.assertContains(page, "Country Group Scholarship")
        self.assertContains(page, "English description")
        self.assertNotContains(page, "বাংলা বিবরণ")

    def test_tiro_bangla_font_files_are_self_hosted(self):
        fonts_dir = Path(settings.BASE_DIR) / "static" / "fonts"
        for name in ("TiroBangla-Regular.ttf", "TiroBangla-Italic.ttf"):
            path = fonts_dir / name
            self.assertTrue(path.exists(), f"{name} is missing from static/fonts/")
            self.assertEqual(path.read_bytes()[:4], b"\x00\x01\x00\x00")
        self.assertTrue((fonts_dir / "HindSiliguri-Regular.ttf").exists())
