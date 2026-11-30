from datetime import date, time
from decimal import Decimal

from django.urls import reverse

from apps.accounts.models import User
from apps.examinations.models import Examination
from apps.results.models import ExamResult
from apps.results.services import save_result
from tests.helpers import ScholarshipTestCase


class OperatorResultTests(ScholarshipTestCase):
    def exam(self, **overrides):
        values = {
            "scholarship_session": self.session,
            "academic_class": self.academic_class,
            "name_bn": "মেধা পরীক্ষা",
            "exam_date": date(2026, 6, 1),
            "start_time": time(10, 0),
            "end_time": time(12, 0),
            "venue": "স্কুল মাঠ",
            "total_marks": 100,
            "status": Examination.Status.DRAFT,
        }
        values.update(overrides)
        return Examination.objects.create(**values)

    def setUp(self):
        super().setUp()
        self.operator2 = User.objects.create_user("operator2", "operator2@example.com", self.password)

    def login_as(self, user):
        self.client.force_login(user)

    def entry_url(self, exam):
        return reverse("results:entry", args=[exam.pk])

    def post_entry(self, exam, student, marks, status="DRAFT"):
        return self.client.post(
            self.entry_url(exam),
            {
                "student_ids": [str(student.pk)],
                f"marks-{student.pk}": marks,
                f"status-{student.pk}": status,
                "page": "1",
            },
        )

    def test_operator_sees_only_own_marks(self):
        student_a = self.register(name_bn="ছাত্র ক", mobile="01711111112")
        student_b = self.register(name_bn="ছাত্র খ", mobile="01711111113")
        exam = self.exam()
        save_result(
            student=student_a,
            examination=exam,
            obtained_marks=Decimal("88"),
            remarks="",
            position=None,
            status=ExamResult.Status.DRAFT,
            actor=self.operator,
        )
        save_result(
            student=student_b,
            examination=exam,
            obtained_marks=Decimal("75"),
            remarks="",
            position=None,
            status=ExamResult.Status.DRAFT,
            actor=self.operator2,
        )
        self.login_as(self.operator)
        page = self.client.get(self.entry_url(exam))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'value="88.00"')
        self.assertNotContains(page, 'value="75.00"')
        self.login_as(self.operator2)
        page = self.client.get(self.entry_url(exam))
        self.assertContains(page, 'value="75.00"')
        self.assertNotContains(page, 'value="88.00"')

    def test_operator_post_for_others_row_is_rejected(self):
        student = self.register()
        exam = self.exam()
        save_result(
            student=student,
            examination=exam,
            obtained_marks=Decimal("88"),
            remarks="",
            position=None,
            status=ExamResult.Status.DRAFT,
            actor=self.operator,
        )
        self.login_as(self.operator2)
        response = self.post_entry(exam, student, "40")
        self.assertEqual(response.status_code, 302)
        result = ExamResult.objects.get(student=student, examination=exam)
        self.assertEqual(result.obtained_marks, Decimal("88"))
        self.assertEqual(result.entered_by, self.operator)

    def test_operator_cannot_approve(self):
        student = self.register()
        exam = self.exam()
        self.login_as(self.operator)
        response = self.post_entry(exam, student, "70", status="APPROVED")
        self.assertEqual(response.status_code, 302)
        result = ExamResult.objects.get(student=student, examination=exam)
        self.assertEqual(result.status, ExamResult.Status.DRAFT)
        self.assertIsNone(result.approved_by)
        self.assertIsNone(result.approved_at)

    def test_operator_can_edit_own_draft(self):
        student = self.register()
        exam = self.exam()
        self.login_as(self.operator)
        self.post_entry(exam, student, "70")
        self.post_entry(exam, student, "75")
        result = ExamResult.objects.get(student=student, examination=exam)
        self.assertEqual(result.obtained_marks, Decimal("75"))
        self.assertEqual(result.status, ExamResult.Status.DRAFT)
        self.assertEqual(result.entered_by, self.operator)

    def test_operator_cannot_change_approved_row(self):
        student = self.register()
        exam = self.exam()
        save_result(
            student=student,
            examination=exam,
            obtained_marks=Decimal("88"),
            remarks="",
            position=None,
            status=ExamResult.Status.APPROVED,
            actor=self.admin,
        )
        self.login_as(self.operator)
        self.post_entry(exam, student, "40")
        result = ExamResult.objects.get(student=student, examination=exam)
        self.assertEqual(result.obtained_marks, Decimal("88"))
        self.assertEqual(result.status, ExamResult.Status.APPROVED)

    def test_admin_sees_all_and_can_approve_without_stealing_authorship(self):
        student_a = self.register(name_bn="ছাত্র ক", mobile="01711111112")
        student_b = self.register(name_bn="ছাত্র খ", mobile="01711111113")
        exam = self.exam()
        save_result(
            student=student_a,
            examination=exam,
            obtained_marks=Decimal("88"),
            remarks="",
            position=None,
            status=ExamResult.Status.DRAFT,
            actor=self.operator,
        )
        save_result(
            student=student_b,
            examination=exam,
            obtained_marks=Decimal("75"),
            remarks="",
            position=None,
            status=ExamResult.Status.DRAFT,
            actor=self.operator2,
        )
        self.login_as(self.admin)
        page = self.client.get(self.entry_url(exam))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'value="88.00"')
        self.assertContains(page, 'value="75.00"')
        self.assertContains(page, "operator")
        self.assertContains(page, "operator2")
        response = self.post_entry(exam, student_a, "88", status="APPROVED")
        self.assertEqual(response.status_code, 302)
        result = ExamResult.objects.get(student=student_a, examination=exam)
        self.assertEqual(result.status, ExamResult.Status.APPROVED)
        self.assertEqual(result.approved_by, self.admin)
        self.assertIsNotNone(result.approved_at)
        # Admin editing the row must not steal authorship.
        self.assertEqual(result.entered_by, self.operator)
