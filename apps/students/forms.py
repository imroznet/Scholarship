from datetime import date, datetime

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.academics.models import AcademicClass
from apps.core.forms import BanglaFormMixin
from apps.institutes.models import Institute
from apps.students.models import CustomStudentField, StudentFieldSetting

DOB_INPUT_FORMAT = "%d/%m/%Y"
DEFAULT_UPAZILA = "সখিপুর"
DEFAULT_DISTRICT = "টাঙ্গাইল"


class DayMonthYearInput(forms.TextInput):
    input_type = "text"

    def __init__(self, attrs=None):
        defaults = {
            "placeholder": "DD/MM/YYYY",
            "inputmode": "numeric",
            "autocomplete": "bday",
            "maxlength": "10",
            "spellcheck": "false",
            "autocapitalize": "off",
            "data-dob-mask": "1",
            "aria-describedby": "id_date_of_birth_helptext",
        }
        if attrs:
            defaults.update(attrs)
        super().__init__(attrs=defaults)

    def format_value(self, value):
        if value in (None, ""):
            return ""
        if isinstance(value, datetime):
            value = value.date()
        if isinstance(value, date):
            return value.strftime(DOB_INPUT_FORMAT)
        return str(value)


class DayMonthYearField(forms.Field):
    widget = DayMonthYearInput
    default_error_messages = {
        "invalid": "জন্ম তারিখ সঠিক নয়। DD/MM/YYYY ফরম্যাটে দিন।",
        "future": "জন্ম তারিখ অতীতের হতে হবে।",
    }

    def to_python(self, value):
        if value in self.empty_values:
            return None
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        try:
            return datetime.strptime(str(value).strip(), DOB_INPUT_FORMAT).date()
        except ValueError as exc:
            raise ValidationError(self.error_messages["invalid"], code="invalid") from exc

    def clean(self, value):
        cleaned = super().clean(value)
        if cleaned is not None and cleaned >= timezone.localdate():
            raise ValidationError(self.error_messages["future"], code="future")
        return cleaned


class StudentForm(BanglaFormMixin, forms.Form):
    name_bn = forms.CharField(label="নাম (বাংলা)", max_length=150)
    name_en = forms.CharField(label="নাম (ইংরেজি)", max_length=150)
    date_of_birth = DayMonthYearField(
        label="জন্ম তারিখ",
        help_text="দিন/মাস/বছর। উদাহরণ: 15/08/2012",
    )
    mobile = forms.CharField(label="মোবাইল", max_length=11)
    father_name = forms.CharField(label="পিতার নাম", max_length=150, required=False)
    father_mobile = forms.CharField(label="পিতার মোবাইল", max_length=11, required=False)
    mother_name = forms.CharField(label="মাতার নাম", max_length=150, required=False)
    mother_mobile = forms.CharField(label="মাতার মোবাইল", max_length=11, required=False)
    village = forms.CharField(label="গ্রাম", max_length=120)
    post_office = forms.CharField(label="ডাকঘর", max_length=120)
    upazila = forms.CharField(label="উপজেলা", max_length=120)
    district = forms.CharField(label="জেলা", max_length=120)
    institute = forms.ModelChoiceField(label="শিক্ষা প্রতিষ্ঠান", queryset=Institute.objects.none())
    academic_class = forms.ModelChoiceField(label="শ্রেণি", queryset=AcademicClass.objects.none())
    photo = forms.FileField(label="ছবি", required=False)
    is_active = forms.BooleanField(label="সক্রিয়", required=False, initial=True)

    def __init__(self, *args, institutes, classes, include_active=False, existing_student=None, **kwargs):
        self.existing_student = existing_student
        super().__init__(*args, **kwargs)
        self.fields["institute"].queryset = institutes
        self.fields["academic_class"].queryset = classes
        requirements = StudentFieldSetting.requirements()
        for name, field in self.fields.items():
            if name in StudentFieldSetting.ALWAYS_REQUIRED:
                field.required = True
            elif name == "photo":
                # The create view enforces the photo switch (stashed upload).
                field.required = False
            elif name in requirements:
                field.required = requirements[name]
        self.active_custom_fields = list(
            CustomStudentField.objects.filter(is_active=True).order_by("display_order", "label_bn")
        )
        for custom in self.active_custom_fields:
            self.fields[custom.form_field_name] = self._custom_form_field(custom)
        self._style_fields()
        self.fields["date_of_birth"].error_messages["invalid"] = DayMonthYearField.default_error_messages["invalid"]
        self.fields["date_of_birth"].error_messages["future"] = DayMonthYearField.default_error_messages["future"]
        if not include_active:
            del self.fields["is_active"]
        if self.is_bound and hasattr(self.data, "copy"):
            upazila = self._location_value("upazila", DEFAULT_UPAZILA)
            district = self._location_value("district", DEFAULT_DISTRICT)
            updated = self.data.copy()
            updated["upazila"] = upazila
            updated["district"] = district
            self.data = updated
        elif self.existing_student is None:
            self.fields["upazila"].initial = DEFAULT_UPAZILA
            self.fields["district"].initial = DEFAULT_DISTRICT

    def _location_value(self, field_name, default):
        raw = (self.data.get(field_name) or "").strip() if hasattr(self.data, "get") else ""
        if raw:
            return raw
        if self.existing_student is not None:
            stored = (getattr(self.existing_student, field_name, "") or "").strip()
            if stored:
                return stored
        return default

    def _custom_form_field(self, custom):
        label = custom.label_bn
        if custom.label_en:
            label = f"{custom.label_bn} ({custom.label_en})"
        if custom.field_type == CustomStudentField.FieldType.DATE:
            return DayMonthYearField(label=label, required=custom.is_required)
        if custom.field_type == CustomStudentField.FieldType.NUMBER:
            return forms.DecimalField(label=label, required=custom.is_required, max_digits=12, decimal_places=2)
        if custom.field_type == CustomStudentField.FieldType.CHOICE:
            choices = [("", "নির্বাচন করুন")] + [(option, option) for option in custom.choices]
            return forms.ChoiceField(label=label, required=custom.is_required, choices=choices)
        return forms.CharField(label=label, required=custom.is_required, max_length=255)

    def clean(self):
        cleaned = super().clean()
        custom_data = {}
        for custom in getattr(self, "active_custom_fields", []):
            value = cleaned.get(custom.form_field_name)
            if value in (None, ""):
                continue
            if custom.field_type == CustomStudentField.FieldType.DATE:
                custom_data[str(custom.pk)] = value.isoformat()
            elif custom.field_type == CustomStudentField.FieldType.NUMBER:
                custom_data[str(custom.pk)] = str(value)
            else:
                custom_data[str(custom.pk)] = str(value).strip()
        cleaned["custom_data"] = custom_data
        return cleaned


def custom_field_initial_values(student):
    """{form field name: value} for a student's stored custom values."""
    initial = {}
    for field in CustomStudentField.objects.filter(is_active=True):
        raw = (student.custom_data or {}).get(str(field.pk), "")
        if raw in (None, ""):
            continue
        if field.field_type == CustomStudentField.FieldType.DATE:
            try:
                initial[field.form_field_name] = date.fromisoformat(str(raw))
            except ValueError:
                initial[field.form_field_name] = raw
        else:
            initial[field.form_field_name] = raw
    return initial


class StudentFieldRequirementForm(BanglaFormMixin, forms.Form):
    """Super-admin toggles: which built-in entry fields are mandatory."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        requirements = StudentFieldSetting.requirements()
        for order, (name, label) in enumerate(StudentFieldSetting.FIELD_LABELS.items()):
            field = forms.BooleanField(label=label, required=False, initial=requirements.get(name, True))
            if name in StudentFieldSetting.ALWAYS_REQUIRED:
                field.disabled = True
                field.initial = True
                field.help_text = "সবসময় আবশ্যক।"
            self.fields[f"required_{name}"] = field
        self._style_fields()


class CustomStudentFieldForm(BanglaFormMixin, forms.ModelForm):
    class Meta:
        model = CustomStudentField
        fields = ["label_bn", "label_en", "field_type", "choices_text", "is_required", "display_order", "is_active"]
        labels = {
            "label_bn": "নাম (বাংলা)",
            "label_en": "নাম (ইংরেজি)",
            "field_type": "ধরন",
            "choices_text": "অপশন (প্রতি লাইনে একটি, শুধু পছন্দের ধরনের জন্য)",
            "is_required": "আবশ্যক",
            "display_order": "ক্রম",
            "is_active": "সক্রিয়",
        }
