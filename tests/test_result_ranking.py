from datetime import date, time
from decimal import Decimal

from django.urls import reverse

from apps.examinations.models import Examination
from apps.results.models import AwardType, ExamResult, Winner
from apps.results.services import (
    rank_results,
    schools_without_winners,
    top_cutoff_count,
)
from tests.helpers import ScholarshipTestCase


class ResultRankingTests(ScholarshipTestCase):
    def setUp(self):
        super().setUp()
        self.institute_b = self.institute.__class__.objects.create(
            name_bn="মডেল উচ্চ বিদ্যালয়",
            name_en="Model High School",
            institute_code="MHS",
            category=self.general,
            district="ঢাকা",
            is_active=True,
        )
        self.exam = Examination.objects.create(
            scholarship_session=self.session,
            academic_class=self.academic_class,
            name_bn="মেধা পরীক্ষা",
            exam_date=date(2026, 6, 1),
            start_time=time(10, 0),
            end_time=time(12, 0),
            venue="স্কুল মাঠ",
            total_marks=100,
            status=Examination.Status.DRAFT,
        )

    def _enter(self, student, marks, status=ExamResult.Status.APPROVED):
        from apps.results.services import save_result

        return save_result(
            student=student,
            examination=self.exam,
            obtained_marks=Decimal(str(marks)),
            remarks="",
            position=None,
            status=status,
            actor=self.admin,
        )

    def _four_results(self):
        self.s1 = self.register()
        self.s2 = self.register(institute=self.institute_b)
        self.s3 = self.register(institute=self.institute_b)
        self.s4 = self.register()
        self._enter(self.s1, 90)
        self._enter(self.s2, 80)
        self._enter(self.s3, 80)
        self._enter(self.s4, 70)
        return rank_results(self.exam)

    def test_overall_rank_shares_ties_and_draft_is_excluded(self):
        self._four_results()
        draft_student = self.register()
        self._enter(draft_student, 99, status=ExamResult.Status.DRAFT)
        ranked = rank_results(self.exam)
        self.assertEqual(
            [(row["overall_rank"], row["result"].student.student_id) for row in ranked],
            [
                (1, self.s1.student_id),
                (2, self.s2.student_id),
                (2, self.s3.student_id),
                (4, self.s4.student_id),
            ],
        )

    def test_school_rank_is_within_each_school(self):
        ranked = self._four_results()
        by_student = {row["result"].student.student_id: row for row in ranked}
        self.assertEqual(by_student[self.s1.student_id]["school_rank"], 1)
        self.assertEqual(by_student[self.s2.student_id]["school_rank"], 1)
        self.assertEqual(by_student[self.s3.student_id]["school_rank"], 1)
        self.assertEqual(by_student[self.s4.student_id]["school_rank"], 2)

    def test_top_count_percentage_and_neither(self):
        self._four_results()
        self.assertEqual(top_cutoff_count(self.exam, 4), None)
        self.exam.top_count = 2
        self.assertEqual(top_cutoff_count(self.exam, 4), 2)
        self.exam.top_count = 99
        self.assertEqual(top_cutoff_count(self.exam, 4), 4)
        self.exam.top_count = None
        self.exam.top_percentage = 50
        self.assertEqual(top_cutoff_count(self.exam, 4), 2)
        self.exam.top_percentage = 30
        self.assertEqual(top_cutoff_count(self.exam, 4), 2)
        self.exam.top_count = 1
        self.assertEqual(top_cutoff_count(self.exam, 4), 1)

    def test_rank_page_and_top_settings_save(self):
        self._four_results()
        self.login("admin")
        response = self.client.get(reverse("results:ranks", args=[self.exam.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.s1.student_id)
        response = self.client.post(
            reverse("results:ranks", args=[self.exam.pk]),
            {"top_percentage": "50", "top_count": ""},
        )
        self.assertEqual(response.status_code, 302)
        self.exam.refresh_from_db()
        self.assertEqual(self.exam.top_percentage, 50)

    def test_zero_winner_filter_and_manual_confirm(self):
        self._four_results()
        self.assertEqual(
            list(schools_without_winners(self.session)),
            [self.institute, self.institute_b],
        )
        award = AwardType.objects.create(name_bn="মেধাবৃত্তি", display_order=1)
        from apps.results.services import create_winner

        create_winner(
            student=self.s1, award_type=award, position=1, amount=None, result=None, actor=self.admin
        )
        self.assertEqual(list(schools_without_winners(self.session)), [self.institute_b])
        self.login("admin")
        response = self.client.get(reverse("results:no_winners"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.institute_b.name_bn)
        self.assertNotContains(response, self.institute.name_bn)
        response = self.client.get(
            reverse("results:no_winner_school", args=[self.institute_b.pk])
        )
        self.assertEqual(response.status_code, 200)
        response = self.client.post(
            reverse("results:no_winner_school", args=[self.institute_b.pk]),
            {
                "student_ids": [str(self.s2.pk)],
                "award_type": str(award.pk),
                "scholarship_amount": "5000",
            },
        )
        self.assertEqual(response.status_code, 302)
        winner = Winner.objects.get(student=self.s2, scholarship_session=self.session)
        self.assertEqual(winner.award_type, award)
        self.assertEqual(winner.position, 2)
        self.assertFalse(winner.is_published)
        self.assertEqual(list(schools_without_winners(self.session)), [])
        # Confirming the same student again is skipped, not duplicated.
        response = self.client.post(
            reverse("results:no_winner_school", args=[self.institute_b.pk]),
            {
                "student_ids": [str(self.s2.pk)],
                "award_type": str(award.pk),
                "scholarship_amount": "5000",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            Winner.objects.filter(student=self.s2, scholarship_session=self.session).count(), 1
        )

    def test_zero_winner_counts_exclude_deleted_students(self):
        self._four_results()
        self.s2.soft_delete()
        self.login("admin")
        response = self.client.get(reverse("results:no_winners"))
        self.assertEqual(response.status_code, 200)
        rows = {institute.pk: count for institute, count in response.context["rows"]}
        self.assertEqual(rows[self.institute.pk], 2)
        self.assertEqual(rows[self.institute_b.pk], 1)

    def test_zero_winner_list_excludes_institute_with_only_deleted_students(self):
        self._four_results()
        self.s2.soft_delete()
        self.s3.soft_delete()
        self.assertEqual(list(schools_without_winners(self.session)), [self.institute])
