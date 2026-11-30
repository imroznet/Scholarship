from django.urls import reverse

from apps.students.forms import StudentForm
from apps.students.models import CustomStudentField, StudentFieldSetting
from tests.helpers import ScholarshipTestCase


class StudentFieldSettingsTests(ScholarshipTestCase):
    def _form(self, **overrides):
        payload = self.form_data(**overrides)
        return StudentForm(
            payload,
            institutes=self.institute.__class__.objects.filter(is_active=True),
            classes=self.academic_class.__class__.objects.filter(is_active=True),
        )

    def test_parent_fields_required_by_default(self):
        form = self._form(father_name="", father_mobile="", mother_name="", mother_mobile="")
        self.assertFalse(form.is_valid())
        self.assertIn("father_name", form.errors)

    def test_parent_fields_can_be_made_optional(self):
        for name in ("father_name", "father_mobile", "mother_name", "mother_mobile"):
            StudentFieldSetting.objects.update_or_create(
                field_name=name, defaults={"is_required": False}
            )
        form = self._form(father_name="", father_mobile="", mother_name="", mother_mobile="")
        self.assertTrue(form.is_valid(), form.errors)

    def test_mobile_and_dob_can_be_made_optional(self):
        StudentFieldSetting.objects.update_or_create(
            field_name="mobile", defaults={"is_required": False}
        )
        StudentFieldSetting.objects.update_or_create(
            field_name="date_of_birth", defaults={"is_required": False}
        )
        student = self.register(mobile="", date_of_birth=None)
        self.assertEqual(student.mobile, "")
        self.assertIsNone(student.date_of_birth)

    def test_mobile_and_dob_required_by_default(self):
        form = StudentForm(
            {**self.form_data(), "mobile": "", "date_of_birth": ""},
            institutes=self.institute.__class__.objects.filter(is_active=True),
            classes=self.academic_class.__class__.objects.filter(is_active=True),
        )
        self.assertFalse(form.is_valid())
        self.assertIn("mobile", form.errors)
        self.assertIn("date_of_birth", form.errors)

    def test_always_required_fields_cannot_be_switched_off(self):
        StudentFieldSetting.objects.update_or_create(
            field_name="name_bn", defaults={"is_required": False}
        )
        StudentFieldSetting.objects.update_or_create(
            field_name="institute", defaults={"is_required": False}
        )
        requirements = StudentFieldSetting.requirements()
        self.assertTrue(requirements["name_bn"])
        self.assertTrue(requirements["institute"])
        self.assertTrue(requirements["academic_class"])

    def test_required_custom_field_blocks_and_optional_custom_field_saves(self):
        field = CustomStudentField.objects.create(
            label_bn="রোল নম্বর", field_type=CustomStudentField.FieldType.TEXT, is_required=True
        )
        form = self._form()
        self.assertFalse(form.is_valid())
        self.assertIn(field.form_field_name, form.errors)
        form = self._form(**{field.form_field_name: "১২"})
        self.assertTrue(form.is_valid(), form.errors)
        student = self.register(custom_data={str(field.pk): "১২"})
        self.assertEqual(student.custom_data, {str(field.pk): "১২"})
        self.assertEqual(student.custom_field_values(), [("রোল নম্বর", "১২")])

    def test_custom_date_field_stores_iso_and_displays_dd_mm_yyyy(self):
        field = CustomStudentField.objects.create(
            label_bn="ভর্তির তারিখ", field_type=CustomStudentField.FieldType.DATE
        )
        form = self._form(**{field.form_field_name: "15/08/2012"})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["custom_data"], {str(field.pk): "2012-08-15"})
        student = self.register(custom_data={str(field.pk): "2012-08-15"})
        self.assertEqual(student.custom_field_values(), [("ভর্তির তারিখ", "15/08/2012")])

    def test_field_settings_page_is_super_admin_only(self):
        self.login("operator")
        self.assertEqual(self.client.get(reverse("students:field_settings")).status_code, 403)
        self.login("admin")
        self.assertEqual(self.client.get(reverse("students:field_settings")).status_code, 200)

    def test_requirement_toggle_and_custom_create_via_page(self):
        self.login("admin")
        response = self.client.post(
            reverse("students:field_settings"),
            {"action": "requirements", "required_mobile": "on"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(StudentFieldSetting.requirements()["father_name"])
        response = self.client.post(
            reverse("students:field_settings"),
            {
                "action": "custom_create",
                "label_bn": "অভিভাবকের পেশা",
                "label_en": "",
                "field_type": "TEXT",
                "choices_text": "",
                "display_order": "1",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(CustomStudentField.objects.filter(label_bn="অভিভাবকের পেশা").exists())

    def test_create_without_photo_when_photo_is_optional(self):
        StudentFieldSetting.objects.update_or_create(
            field_name="photo", defaults={"is_required": False}
        )
        self.login("admin")
        response = self.client.post(reverse("students:create"), self.form_data())
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith("/dashboard/students/"))
        student = self.institute.students.get()
        self.assertFalse(bool(student.photo))

    def test_create_without_photo_is_rejected_when_photo_is_required(self):
        self.login("admin")
        response = self.client.post(reverse("students:create"), self.form_data())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "শিক্ষার্থীর ছবি আবশ্যক।")
