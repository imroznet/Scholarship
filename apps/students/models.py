import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from apps.core.models import TimeStampedModel
from apps.verification.statuses import VerificationStatus

MOBILE_PATTERN = r"^01[3-9]\d{8}$"


def student_photo_path(instance, filename):
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "jpg"
    if ext not in {"png", "jpg", "jpeg", "webp"}:
        ext = "jpg"
    return f"private/students/{uuid.uuid4().hex}.{ext}"


class StudentQuerySet(models.QuerySet):
    def alive(self):
        return self.filter(deleted_at__isnull=True)


class StudentSequence(TimeStampedModel):
    scholarship_session = models.OneToOneField(
        "scholarship_sessions.ScholarshipSession",
        on_delete=models.CASCADE,
        related_name="student_sequence",
    )
    prefix = models.CharField(max_length=20)
    last_number = models.PositiveIntegerField(default=0)
    certificate_last_number = models.PositiveIntegerField(default=0)

    def __str__(self):
        return self.prefix


class StudentFieldSetting(TimeStampedModel):
    """Per-field mandatory switch for the student entry form.

    One row per built-in entry field. ``name_bn``, ``institute`` and
    ``academic_class`` are always required: the student ID, the category
    snapshot and every ranking depend on them, so their rows are forced
    required no matter what is stored.
    """

    ALWAYS_REQUIRED = {"name_bn", "institute", "academic_class"}
    FIELD_LABELS = {
        "name_bn": "নাম (বাংলা)",
        "name_en": "নাম (ইংরেজি)",
        "date_of_birth": "জন্ম তারিখ",
        "mobile": "মোবাইল",
        "father_name": "পিতার নাম",
        "father_mobile": "পিতার মোবাইল",
        "mother_name": "মাতার নাম",
        "mother_mobile": "মাতার মোবাইল",
        "village": "গ্রাম",
        "post_office": "ডাকঘর",
        "upazila": "উপজেলা",
        "district": "জেলা",
        "institute": "শিক্ষা প্রতিষ্ঠান",
        "academic_class": "শ্রেণি",
        "photo": "ছবি",
    }
    DEFAULT_REQUIRED = {
        "name_bn": True,
        "name_en": True,
        "date_of_birth": True,
        "mobile": True,
        "father_name": True,
        "father_mobile": True,
        "mother_name": True,
        "mother_mobile": True,
        "village": True,
        "post_office": True,
        "upazila": True,
        "district": True,
        "institute": True,
        "academic_class": True,
        "photo": True,
    }

    field_name = models.CharField(max_length=32, unique=True)
    is_required = models.BooleanField(default=True)
    display_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["display_order", "field_name"]

    def __str__(self):
        return self.field_name

    @classmethod
    def requirements(cls):
        """Return {field_name: is_required}, seeding missing rows first.

        Parent-field rows are seeded from the old
        ``WebsiteSetting.parent_fields_required`` switch so existing
        installations keep their behaviour. Always-required fields are
        forced True here even if a stored row says otherwise.
        """
        try:
            rows = {row.field_name: row.is_required for row in cls.objects.all()}
        except Exception:
            return dict(cls.DEFAULT_REQUIRED)
        missing = [name for name in cls.DEFAULT_REQUIRED if name not in rows]
        if missing:
            parent_required = True
            try:
                from apps.core.models import WebsiteSetting

                parent_required = WebsiteSetting.load().parent_fields_required
            except Exception:
                pass
            for order, name in enumerate(cls.DEFAULT_REQUIRED):
                if name not in missing:
                    continue
                required = cls.DEFAULT_REQUIRED[name]
                if name in ("father_name", "father_mobile", "mother_name", "mother_mobile"):
                    required = parent_required
                if name in cls.ALWAYS_REQUIRED:
                    required = True
                cls.objects.get_or_create(
                    field_name=name,
                    defaults={"is_required": required, "display_order": order},
                )
            rows = {row.field_name: row.is_required for row in cls.objects.all()}
        for name in cls.ALWAYS_REQUIRED:
            rows[name] = True
        return rows


class CustomStudentField(TimeStampedModel):
    """An extra field a super-admin adds to the student entry form."""

    class FieldType(models.TextChoices):
        TEXT = "TEXT", "লেখা"
        NUMBER = "NUMBER", "সংখ্যা"
        DATE = "DATE", "তারিখ"
        CHOICE = "CHOICE", "পছন্দ"

    label_bn = models.CharField(max_length=150)
    label_en = models.CharField(max_length=150, blank=True)
    field_type = models.CharField(max_length=16, choices=FieldType.choices, default=FieldType.TEXT)
    choices_text = models.TextField(
        blank=True,
        help_text="পছন্দের ধরনের ক্ষেত্রে প্রতি লাইনে একটি অপশন লিখুন।",
    )
    is_required = models.BooleanField(default=False)
    display_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["display_order", "label_bn"]

    def __str__(self):
        return self.label_bn

    @property
    def choices(self):
        return [line.strip() for line in self.choices_text.splitlines() if line.strip()]

    @property
    def form_field_name(self):
        return f"custom_{self.pk}"


class Student(TimeStampedModel):
    scholarship_session = models.ForeignKey(
        "scholarship_sessions.ScholarshipSession",
        on_delete=models.PROTECT,
        related_name="students",
    )
    student_id = models.CharField(max_length=32, unique=True)
    name_bn = models.CharField(max_length=150)
    name_en = models.CharField(max_length=150, blank=True)
    photo = models.ImageField(upload_to=student_photo_path, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    mobile = models.CharField(max_length=11, blank=True)
    father_name = models.CharField(max_length=150, blank=True)
    father_mobile = models.CharField(max_length=11, blank=True)
    mother_name = models.CharField(max_length=150, blank=True)
    mother_mobile = models.CharField(max_length=11, blank=True)
    village = models.CharField(max_length=120, blank=True)
    post_office = models.CharField(max_length=120, blank=True)
    upazila = models.CharField(max_length=120, blank=True)
    district = models.CharField(max_length=120, blank=True)
    custom_data = models.JSONField(default=dict, blank=True)
    institute = models.ForeignKey(
        "institutes.Institute",
        on_delete=models.PROTECT,
        related_name="students",
    )
    category = models.ForeignKey(
        "institutes.Category",
        on_delete=models.PROTECT,
        related_name="students",
    )
    category_name_bn = models.CharField(max_length=100)
    academic_class = models.ForeignKey(
        "academics.AcademicClass",
        on_delete=models.PROTECT,
        related_name="students",
    )
    verification_status = models.CharField(
        max_length=32,
        choices=VerificationStatus.choices,
        default=VerificationStatus.PENDING,
        db_index=True,
    )
    registered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="registered_students",
    )
    is_active = models.BooleanField(default=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    objects = StudentQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["mobile"]),
            models.Index(fields=["name_bn"]),
            models.Index(fields=["scholarship_session", "deleted_at"]),
            models.Index(fields=["academic_class"]),
            models.Index(fields=["institute"]),
            models.Index(fields=["category"]),
        ]

    def __str__(self):
        return f"{self.student_id} · {self.name_bn}"

    @property
    def is_deleted(self):
        return self.deleted_at is not None

    def age_on(self, day):
        return day.year - self.date_of_birth.year - (
            (day.month, day.day) < (self.date_of_birth.month, self.date_of_birth.day)
        )

    def custom_field_values(self):
        """[(label, display value)] for active custom fields with a value."""
        from datetime import date as date_cls

        values = []
        for field in CustomStudentField.objects.filter(is_active=True):
            raw = (self.custom_data or {}).get(str(field.pk), "")
            if raw in (None, ""):
                continue
            display = raw
            if field.field_type == CustomStudentField.FieldType.DATE:
                try:
                    display = date_cls.fromisoformat(str(raw)).strftime("%d/%m/%Y")
                except ValueError:
                    display = raw
            values.append((field.label_bn, display))
        return values

    def clean(self):
        import re

        from apps.core.models import WebsiteSetting

        errors = {}
        if self.mobile and not re.fullmatch(MOBILE_PATTERN, self.mobile):
            errors["mobile"] = "মোবাইল নম্বর 01XXXXXXXXX ফরম্যাটে দিন।"
        for field in ("father_mobile", "mother_mobile"):
            value = getattr(self, field)
            if value and not re.fullmatch(MOBILE_PATTERN, value):
                errors[field] = "মোবাইল নম্বর 01XXXXXXXXX ফরম্যাটে দিন।"
        requirements = StudentFieldSetting.requirements()
        for field in (
            "name_bn",
            "name_en",
            "date_of_birth",
            "mobile",
            "father_name",
            "father_mobile",
            "mother_name",
            "mother_mobile",
            "village",
            "post_office",
            "upazila",
            "district",
            "institute",
            "academic_class",
        ):
            if requirements.get(field) and not getattr(self, field, None):
                errors[field] = "এই ঘরটি আবশ্যক।"
        for field in CustomStudentField.objects.filter(is_active=True, is_required=True):
            raw = (self.custom_data or {}).get(str(field.pk), "")
            if raw in (None, ""):
                errors.setdefault("custom_data", []).append(f"{field.label_bn} আবশ্যক।")
        settings_obj = WebsiteSetting.load()
        if self.date_of_birth:
            today = timezone.localdate()
            if self.date_of_birth >= today:
                errors["date_of_birth"] = "জন্ম তারিখ অতীতের হতে হবে।"
            else:
                age = self.age_on(today)
                if age < settings_obj.min_student_age or age > settings_obj.max_student_age:
                    errors["date_of_birth"] = (
                        f"বয়স {settings_obj.min_student_age} থেকে {settings_obj.max_student_age} বছরের মধ্যে হতে হবে।"
                    )
        if self.institute_id and self.category_id and self.institute.category_id != self.category_id:
            errors["category"] = "বিভাগ প্রতিষ্ঠানের বিভাগের সাথে মিলতে হবে।"
        if errors:
            raise ValidationError(errors)

    def soft_delete(self):
        self.deleted_at = timezone.now()
        self.is_active = False
        self.save(update_fields=["deleted_at", "is_active", "updated_at"])
