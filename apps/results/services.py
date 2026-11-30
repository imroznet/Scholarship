from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.audit.services import log_action
from apps.results.models import ExamResult, Winner, WinnerAnnouncement
from apps.sessions.models import ScholarshipSession


def save_result(*, student, examination, obtained_marks, remarks, position, status, actor, request=None):
    if student.deleted_at:
        raise ValidationError("মুছে ফেলা শিক্ষার্থীর ফলাফল দেওয়া যাবে না।")
    if student.scholarship_session_id != examination.scholarship_session_id:
        raise ValidationError("শিক্ষার্থী এই সেশনের নয়।")
    if student.academic_class_id != examination.academic_class_id:
        raise ValidationError("শিক্ষার্থীর শ্রেণি পরীক্ষার শ্রেণির সাথে মিলছে না।")
    if status not in ExamResult.Status.values:
        raise ValidationError("অবৈধ ফলাফল অবস্থা।")
    obtained = Decimal(obtained_marks)
    total = Decimal(examination.total_marks)
    if obtained < 0 or obtained > total:
        raise ValidationError("নম্বর ঋণাত্মক বা মোট নম্বরের বেশি হতে পারবে না।")
    with transaction.atomic():
        existing = (
            ExamResult.objects.select_for_update()
            .filter(student=student, examination=examination)
            .first()
        )
        before = None
        if existing:
            before = {
                "obtained_marks": str(existing.obtained_marks),
                "status": existing.status,
                "position": existing.position,
                "remarks": existing.remarks,
            }
            result = existing
        else:
            result = ExamResult(student=student, examination=examination, entered_by=actor)
        result.obtained_marks = obtained
        result.total_marks = total
        result.remarks = (remarks or "").strip()
        result.position = position
        result.status = status
        if status == ExamResult.Status.APPROVED:
            result.approved_by = actor
            result.approved_at = timezone.now()
        else:
            result.approved_by = None
            result.approved_at = None
        result.full_clean()
        result.save()
        log_action(
            request=request,
            action="result.save",
            instance=result,
            changes={"before": before, "after": {"obtained_marks": str(obtained), "status": status, "position": position}},
        )
        return result


def create_winner(*, student, award_type, position, amount, result, actor, request=None):
    if student.deleted_at or not student.is_active:
        raise ValidationError("নিষ্ক্রিয় বা মুছে ফেলা শিক্ষার্থীকে বিজয়ী করা যাবে না।")
    winner = Winner(
        student=student,
        scholarship_session=student.scholarship_session,
        award_type=award_type,
        position=position,
        scholarship_amount=amount,
        result_reference=result,
        is_published=False,
        published_at=None,
        created_by=actor,
    )
    winner.full_clean()
    winner.save()
    log_action(request=request, action="winner.create", instance=winner, changes={"published": False})
    return winner


def set_winner_publication(*, winner, publish, actor, request=None):
    with transaction.atomic():
        winner = Winner.objects.select_for_update().select_related("student").get(pk=winner.pk)
        if winner.student.scholarship_session_id != winner.scholarship_session_id:
            raise ValidationError("শিক্ষার্থী এই স্কলারশিপ সেশনের নয়।")
        if winner.student.deleted_at:
            raise ValidationError("মুছে ফেলা শিক্ষার্থীর বিজয় প্রকাশ করা যাবে না।")
        winner.is_published = bool(publish)
        winner.published_at = timezone.now() if publish else None
        winner.save(update_fields=["is_published", "published_at", "updated_at"])
        log_action(
            request=request,
            action="winner.publish" if publish else "winner.unpublish",
            instance=winner,
            changes={"is_published": winner.is_published},
        )
        if publish:
            feature_session_announcement(
                session=winner.scholarship_session,
                actor=actor,
                request=request,
            )
        return winner


def feature_session_announcement(*, session, actor, request=None, bump=False):
    """Publish and feature the session announcement without removing winners."""
    now = timezone.now()
    with transaction.atomic():
        ScholarshipSession.objects.select_for_update().get(pk=session.pk)
        announcement = (
            WinnerAnnouncement.objects.select_for_update()
            .filter(scholarship_session=session)
            .first()
        )
        if announcement is None:
            announcement = WinnerAnnouncement(
                scholarship_session=session,
                is_published=True,
                is_featured=True,
                published_at=now,
                publication_version=1,
                archived_at=None,
                created_by=actor,
            )
            announcement.save()
            created = True
        else:
            was_live = (
                announcement.is_published
                and announcement.is_featured
                and announcement.archived_at is None
            )
            created = False
            if bump or not was_live:
                announcement.publication_version = announcement.publication_version + 1
            announcement.is_published = True
            announcement.is_featured = True
            announcement.archived_at = None
            announcement.published_at = now
            announcement.save(
                update_fields=[
                    "is_published",
                    "is_featured",
                    "archived_at",
                    "published_at",
                    "publication_version",
                    "updated_at",
                ]
            )
        log_action(
            request=request,
            action="announcement.feature",
            instance=announcement,
            changes={"created": created, "publication_version": announcement.publication_version},
        )
        return announcement


def archive_announcement(*, announcement, actor, request=None):
    announcement.is_featured = False
    announcement.archived_at = timezone.now()
    announcement.save(update_fields=["is_featured", "archived_at", "updated_at"])
    log_action(
        request=request,
        action="announcement.archive",
        instance=announcement,
        changes={"archived": True, "actor": getattr(actor, "pk", None)},
    )
    return announcement


def unpublish_announcement(*, announcement, actor, request=None):
    announcement.is_published = False
    announcement.is_featured = False
    announcement.save(update_fields=["is_published", "is_featured", "updated_at"])
    log_action(
        request=request,
        action="announcement.unpublish",
        instance=announcement,
        changes={"is_published": False, "actor": getattr(actor, "pk", None)},
    )
    return announcement


def rank_results(exam):
    """Competition ranks for one examination, from APPROVED results only.

    Returns a list of {"result", "overall_rank", "school_rank"} ordered by
    marks descending. Equal marks share a rank (1, 2, 2, 4); display order
    inside a tie is by student ID so it is deterministic.
    """
    results = list(
        ExamResult.objects.filter(examination=exam, status=ExamResult.Status.APPROVED)
        .select_related("student", "student__institute")
        .order_by("-obtained_marks", "student__student_id")
    )
    ranked = []
    previous_marks = None
    overall_rank = 0
    school_seen = {}
    school_rank = {}
    for position, result in enumerate(results, start=1):
        if result.obtained_marks != previous_marks:
            overall_rank = position
            previous_marks = result.obtained_marks
        institute_id = result.student.institute_id
        school_seen[institute_id] = school_seen.get(institute_id, 0) + 1
        if result.obtained_marks != school_rank.get(institute_id, (None, None))[0]:
            school_rank[institute_id] = (result.obtained_marks, school_seen[institute_id])
        ranked.append(
            {
                "result": result,
                "overall_rank": overall_rank,
                "school_rank": school_rank[institute_id][1],
            }
        )
    return ranked


def top_cutoff_count(exam, approved_total):
    """How many top-ranked students qualify, from the exam's settings.

    ``top_count`` wins when both are set; otherwise ``top_percentage`` of
    the approved total, rounded up. Returns None when neither is set.
    """
    import math

    if exam.top_count:
        return min(exam.top_count, approved_total)
    if exam.top_percentage:
        return min(approved_total, math.ceil(approved_total * exam.top_percentage / 100))
    return None


def schools_without_winners(session):
    """Institutes in the session with zero winners across ALL classes."""
    from apps.institutes.models import Institute

    winner_institute_ids = set(
        Winner.objects.filter(scholarship_session=session).values_list(
            "student__institute_id", flat=True
        )
    )
    return (
        Institute.objects.filter(
            students__scholarship_session=session,
            students__deleted_at__isnull=True,
        )
        .exclude(pk__in=winner_institute_ids)
        .distinct()
        .order_by("name_bn")
    )
