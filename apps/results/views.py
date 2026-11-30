from decimal import InvalidOperation

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import models as db_models
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from apps.accounts.mixins import StaffRequiredMixin, SuperAdminRequiredMixin
from apps.audit.services import log_action
from apps.core.models import WebsiteSetting
from apps.examinations.models import Examination
from apps.institutes.models import Institute
from apps.results.forms import AwardTypeForm, TopSettingsForm, WinnerForm, ZeroWinnerConfirmForm
from apps.results.models import AwardType, ExamResult, Winner, WinnerAnnouncement
from apps.results.services import (
    archive_announcement,
    create_winner,
    feature_session_announcement,
    rank_results,
    save_result,
    schools_without_winners,
    set_winner_publication,
    top_cutoff_count,
    unpublish_announcement,
)
from apps.sessions.selectors import get_active_session
from apps.students.models import Student


class ResultHomeView(StaffRequiredMixin, View):
    def get(self, request):
        exams = Examination.objects.select_related("scholarship_session", "academic_class")
        return render(request, "results/home.html", {"exams": exams, "page_title": "ফলাফল ব্যবস্থাপনা"})


class ResultEntryView(StaffRequiredMixin, View):
    def _exam(self, exam_id):
        return get_object_or_404(
            Examination.objects.select_related("academic_class", "scholarship_session"),
            pk=exam_id,
        )

    def _page(self, request, exam):
        students = Student.objects.alive().filter(
            scholarship_session=exam.scholarship_session,
            academic_class=exam.academic_class,
            is_active=True,
        ).select_related("institute").order_by("student_id")
        paginator = Paginator(students, WebsiteSetting.load().students_per_page)
        page = paginator.get_page(request.GET.get("page") or 1)
        existing_query = ExamResult.objects.filter(
            examination=exam, student_id__in=[student.pk for student in page]
        ).select_related("entered_by")
        if not request.user.is_super_admin:
            # Operators see only their own entries; other rows look blank.
            existing_query = existing_query.filter(entered_by=request.user)
        existing = {result.student_id: result for result in existing_query}
        for student in page:
            student.result_row = existing.get(student.pk)
        return page

    def get(self, request, exam_id):
        exam = self._exam(exam_id)
        return render(
            request,
            "results/entry.html",
            {"exam": exam, "page_obj": self._page(request, exam), "page_title": "ফলাফল এন্ট্রি", "statuses": ExamResult.Status.choices},
        )

    def post(self, request, exam_id):
        exam = self._exam(exam_id)
        raw_ids = [int(pk) for pk in request.POST.getlist("student_ids") if str(pk).isdigit()]
        allowed = {
            student.pk: student
            for student in Student.objects.alive().filter(
                pk__in=raw_ids,
                scholarship_session=exam.scholarship_session,
                academic_class=exam.academic_class,
            )
        }
        is_operator = not request.user.is_super_admin
        existing = {
            result.student_id: result
            for result in ExamResult.objects.filter(examination=exam, student_id__in=list(allowed))
        }
        try:
            with transaction.atomic():
                for pk, student in allowed.items():
                    raw_marks = (request.POST.get(f"marks-{pk}") or "").strip()
                    if raw_marks == "":
                        continue
                    if is_operator:
                        row = existing.get(pk)
                        if row is not None and row.status == ExamResult.Status.APPROVED:
                            # Approved rows are read-only for operators; re-saving
                            # must not silently un-approve them.
                            continue
                        if row is not None and row.entered_by_id != request.user.pk:
                            raise ValidationError("অন্যের দেওয়া ফলাফল পরিবর্তন করা যাবে না।")
                    status = request.POST.get(f"status-{pk}") or ExamResult.Status.DRAFT
                    if status not in ExamResult.Status.values:
                        raise ValidationError("অবৈধ ফলাফল অবস্থা।")
                    if is_operator:
                        # Operators can only save drafts; approval is the admin's job.
                        status = ExamResult.Status.DRAFT
                    position_raw = (request.POST.get(f"position-{pk}") or "").strip()
                    position = int(position_raw) if position_raw.isdigit() else None
                    save_result(
                        student=student,
                        examination=exam,
                        obtained_marks=raw_marks,
                        remarks=request.POST.get(f"remarks-{pk}", ""),
                        position=position,
                        status=status,
                        actor=request.user,
                        request=request,
                    )
        except (ValidationError, InvalidOperation, ValueError) as exc:
            message = " ".join(getattr(exc, "messages", []) or [str(exc)])
            messages.error(request, message or "ফলাফল সংরক্ষণ করা যায়নি।")
        else:
            messages.success(request, "ফলাফল সংরক্ষণ হয়েছে। বিজয়ী স্বয়ংক্রিয়ভাবে নির্বাচিত হয়নি।")
        return redirect(f"/dashboard/results/{exam.pk}/?page={request.POST.get('page') or 1}")


class WinnerListView(SuperAdminRequiredMixin, View):
    def get(self, request):
        winners = Winner.objects.select_related(
            "student", "student__institute", "student__academic_class", "award_type", "scholarship_session", "certificate"
        )
        session = get_active_session()
        announcement = None
        if session is not None:
            announcement = WinnerAnnouncement.objects.filter(scholarship_session=session).first()
        return render(
            request,
            "results/winners.html",
            {
                "winners": winners,
                "form": WinnerForm(),
                "award_form": AwardTypeForm(),
                "awards": AwardType.objects.all(),
                "announcement": announcement,
                "page_title": "বিজয়ী ব্যবস্থাপনা",
            },
        )

    def post(self, request):
        if request.POST.get("form") == "award":
            form = AwardTypeForm(request.POST)
            if form.is_valid():
                award = form.save()
                log_action(request=request, action="award.create", instance=award)
                messages.success(request, "পুরস্কারের ধরন সংরক্ষণ হয়েছে।")
            else:
                messages.error(request, "পুরস্কারের তথ্য সঠিক নয়।")
            return redirect("winners:list")
        form = WinnerForm(request.POST)
        if form.is_valid():
            result = None
            result_id = form.cleaned_data.get("result_reference")
            if result_id:
                result = ExamResult.objects.filter(pk=result_id, student=form.cleaned_data["student"]).first()
            try:
                create_winner(
                    student=form.cleaned_data["student"],
                    award_type=form.cleaned_data["award_type"],
                    position=form.cleaned_data.get("position"),
                    amount=form.cleaned_data.get("scholarship_amount"),
                    result=result,
                    actor=request.user,
                    request=request,
                )
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
            else:
                messages.success(request, "বিজয়ী নির্বাচন সংরক্ষণ হয়েছে। এখনো প্রকাশিত হয়নি।")
        else:
            messages.error(request, "বিজয়ীর তথ্য সঠিক নয়।")
        return redirect("winners:list")


class WinnerAnnouncementManageView(SuperAdminRequiredMixin, View):
    def post(self, request):
        session = get_active_session()
        if session is None:
            messages.error(request, "কোনো সক্রিয় স্কলারশিপ সেশন নেই।")
            return redirect("winners:list")
        action = request.POST.get("action")
        announcement = WinnerAnnouncement.objects.filter(scholarship_session=session).first()
        try:
            if action == "feature":
                feature_session_announcement(session=session, actor=request.user, request=request, bump=True)
                messages.success(request, "বিজয়ী ঘোষণা প্রকাশিত ও ফিচার করা হয়েছে।")
            elif action == "archive" and announcement is not None:
                archive_announcement(announcement=announcement, actor=request.user, request=request)
                messages.success(request, "ঘোষণা আর্কাইভ করা হয়েছে। পুরনো বিজয়ী তালিকা মুছে ফেলা হয়নি।")
            elif action == "unpublish" and announcement is not None:
                unpublish_announcement(announcement=announcement, actor=request.user, request=request)
                messages.success(request, "ঘোষণা অপ্রকাশিত করা হয়েছে।")
            else:
                messages.error(request, "ঘোষণা হালনাগাদ করা যায়নি।")
        except ValidationError as exc:
            messages.error(request, " ".join(getattr(exc, "messages", []) or [str(exc)]))
        return redirect("winners:list")


class WinnerPublishView(SuperAdminRequiredMixin, View):
    def post(self, request, pk):
        winner = get_object_or_404(Winner.objects.select_related("student"), pk=pk)
        publish = request.POST.get("publish") == "1"
        try:
            set_winner_publication(winner=winner, publish=publish, actor=request.user, request=request)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, "প্রকাশনা হালনাগাদ হয়েছে।" if publish else "প্রকাশনা প্রত্যাহার হয়েছে।")
        return redirect("winners:list")


class WinnerPrintView(SuperAdminRequiredMixin, View):
    def get(self, request):
        winners = Winner.objects.filter(is_published=True).select_related(
            "student", "student__institute", "student__academic_class", "student__category", "award_type", "scholarship_session"
        )
        return render(request, "results/print_winners.html", {"winners": winners, "page_title": "বিজয়ী তালিকা"})


class ResultRankView(SuperAdminRequiredMixin, View):
    """Overall + per-school rank lists for one examination (one class)."""

    def _exam(self, exam_id):
        return get_object_or_404(
            Examination.objects.select_related("academic_class", "scholarship_session"),
            pk=exam_id,
        )

    def get(self, request, exam_id):
        exam = self._exam(exam_id)
        ranked = rank_results(exam)
        cutoff = top_cutoff_count(exam, len(ranked))
        top = ranked[:cutoff] if cutoff is not None else []
        by_school = {}
        for row in ranked:
            by_school.setdefault(row["result"].student.institute, []).append(row)
        return render(
            request,
            "results/ranks.html",
            {
                "exam": exam,
                "ranked": ranked,
                "top": top,
                "cutoff": cutoff,
                "by_school": by_school,
                "form": TopSettingsForm(instance=exam),
                "page_title": "র‍্যাঙ্ক তালিকা",
            },
        )

    def post(self, request, exam_id):
        exam = self._exam(exam_id)
        form = TopSettingsForm(request.POST, instance=exam)
        if form.is_valid():
            form.save()
            messages.success(request, "শীর্ষ সীমা সংরক্ষণ হয়েছে।")
        else:
            messages.error(request, "শীর্ষ সীমা সঠিক নয়।")
        return redirect("results:ranks", exam_id=exam.pk)


class ZeroWinnerSchoolsView(SuperAdminRequiredMixin, View):
    """Institutes in the active session with no winner in any class."""

    def get(self, request):
        session = get_active_session()
        institutes = schools_without_winners(session) if session is not None else []
        counts = {}
        if session is not None:
            for row in (
                Student.objects.alive()
                .filter(scholarship_session=session)
                .values("institute_id")
                .annotate(total=db_models.Count("id"))
            ):
                counts[row["institute_id"]] = row["total"]
        rows = [(institute, counts.get(institute.pk, 0)) for institute in institutes]
        return render(
            request,
            "results/no_winners.html",
            {"session": session, "rows": rows, "page_title": "বৃত্তি না পাওয়া প্রতিষ্ঠান"},
        )


class ZeroWinnerSchoolView(SuperAdminRequiredMixin, View):
    """Pick students from a zero-winner school and confirm their scholarship."""

    def _sections(self, session, institute):
        sections = []
        students = []
        exams = Examination.objects.filter(scholarship_session=session).select_related(
            "academic_class"
        )
        for exam in exams:
            rows = [
                row
                for row in rank_results(exam)
                if row["result"].student.institute_id == institute.pk
            ]
            if rows:
                sections.append((exam, rows))
                students.extend(row["result"].student for row in rows)
        return sections, students

    def get(self, request, institute_id):
        session = get_active_session()
        institute = get_object_or_404(Institute, pk=institute_id)
        sections, students = self._sections(session, institute) if session is not None else ([], [])
        return render(
            request,
            "results/no_winner_school.html",
            {
                "session": session,
                "institute": institute,
                "sections": sections,
                "form": ZeroWinnerConfirmForm(students=students),
                "page_title": institute.name_bn,
            },
        )

    def post(self, request, institute_id):
        session = get_active_session()
        institute = get_object_or_404(Institute, pk=institute_id)
        sections, students = self._sections(session, institute) if session is not None else ([], [])
        by_pk = {student.pk: student for student in students}
        rank_by_pk = {
            row["result"].student_id: row for _exam, rows in sections for row in rows
        }
        form = ZeroWinnerConfirmForm(request.POST, students=students)
        if not form.is_valid():
            messages.error(request, "নির্বাচন সঠিক নয়।")
            return redirect("results:no_winner_school", institute_id=institute.pk)
        created = []
        skipped = []
        for raw_pk in form.cleaned_data["student_ids"]:
            student = by_pk.get(int(raw_pk))
            if student is None:
                continue
            if Winner.objects.filter(student=student, scholarship_session=session).exists():
                skipped.append(student.student_id)
                continue
            row = rank_by_pk.get(student.pk)
            try:
                create_winner(
                    student=student,
                    award_type=form.cleaned_data["award_type"],
                    position=row["overall_rank"] if row else None,
                    amount=form.cleaned_data.get("scholarship_amount"),
                    result=row["result"] if row else None,
                    actor=request.user,
                    request=request,
                )
            except ValidationError as exc:
                skipped.append(student.student_id)
                messages.error(request, " ".join(exc.messages))
            else:
                created.append(student.student_id)
        if created:
            messages.success(
                request,
                f"{len(created)} জন শিক্ষার্থীকে বিজয়ী হিসেবে সংরক্ষণ হয়েছে। এখনো প্রকাশিত হয়নি।",
            )
        if skipped:
            messages.warning(request, f"বাদ পড়েছে: {', '.join(skipped)}")
        return redirect("results:no_winner_school", institute_id=institute.pk)
