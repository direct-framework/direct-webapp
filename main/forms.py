"""Forms module for the main app."""

from typing import Any

from crispy_forms.helper import FormHelper
from crispy_forms.layout import HTML, Div, Layout, Submit
from django import forms
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from django_registration.forms import (
    RegistrationFormTermsOfService,
    RegistrationFormUniqueEmail,
)

from .models import Profile, Skill, SkillLevel, SkillProfile, Team, User
from .team_services import create_team


def _build_tos_form_label() -> str:
    html_anchor = '<a href="{}" target="_blank" rel="noopener noreferrer">'
    return format_html(
        f"I have read and agree to the {html_anchor} Terms and Conditions</a>"
        f" and {html_anchor}Privacy Policy</a>.",
        reverse("terms"),
        reverse("privacy"),
    )


class RegistrationForm(RegistrationFormUniqueEmail, RegistrationFormTermsOfService):
    """Inherit from provided Registration Forms to include additional fields.

    This form ensures:
    - The email is unique.
    - There is a mandatory checkbox to agree to the terms of service and privacy policy.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Override the constructor to include links in the `tos` field label."""
        super().__init__(*args, **kwargs)
        self.fields["tos"].label = _(_build_tos_form_label())

    def clean(self) -> dict[str, Any] | None:
        """Ensure that the Terms are agreed to and assign them to the user instance."""
        agreed = self.cleaned_data.get("tos")
        if agreed is not True:
            raise ValidationError(
                {
                    "tos": _(
                        "The Terms and Conditions and Privacy Policy must be agreed to."
                    )
                }
            )

        self.instance.agreed_to_tos = agreed
        self.instance.date_agreed = timezone.now()
        return super().clean()


class TermsAcceptanceForm(forms.Form):
    """Simple form that requires terms acceptance for existing users."""

    tos = forms.BooleanField(required=True)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Include links to terms and privacy pages in the checkbox label."""
        super().__init__(*args, **kwargs)
        self.fields["tos"].label = _(_build_tos_form_label())


class TeamCreateForm(forms.ModelForm[Team]):
    """Collect the details a user can set when creating a team."""

    class Meta:
        """Use the team model's name and description fields."""

        model = Team
        fields = ("name", "description")

    def validate_unique(self) -> None:
        """Report unusable team URLs on the name field, after checking the name."""
        super().validate_unique()
        if "name" not in self.cleaned_data:
            return

        # The model generates the slug during validation, but the form excludes it.
        slug = self.instance.slug
        if not slug:
            self.add_error("name", _("Choose a name that can be used in a team URL."))
            return

        slug_field = Team._meta.get_field("slug")
        try:
            slug_field.run_validators(slug)
        except ValidationError:
            self.add_error("name", _("Choose a name that can be used in a team URL."))
            return

        if Team.objects.filter(slug=slug).exists():
            self.add_error(
                "name", _("Choose a different name. The team URL is already in use.")
            )

    def create_for(self, user: User) -> Team | None:
        """Create the team from valid input, or report a new name or URL conflict."""
        try:
            return create_team(
                user=user,
                name=self.cleaned_data["name"],
                description=self.cleaned_data["description"],
            )
        except (ValidationError, IntegrityError):
            # Another request may have claimed the name or slug since validation.
            self.validate_unique()
            if not self.has_error("name"):
                raise
            return None


class SkillProfileForm(forms.Form):
    """Form for creating SkillProfiles for all skills in the database."""

    def __init__(self, *args: Any, profile: Profile, **kwargs: Any) -> None:
        """Initialize the form with a field for each skill."""
        self.profile = profile
        super().__init__(*args, **kwargs)

        # Get all skills, ordered by competency for better organization
        skills = Skill.objects.select_related(
            "competency", "competency__competency_domain"
        ).order_by("competency__competency_domain__name", "competency__name", "name")

        # Get all skill levels for the choice field
        skill_levels = SkillLevel.objects.all().order_by("level")
        skill_level_choices = [
            (level.id, f"{level.level} - {level.name}") for level in skill_levels
        ]

        # Store skill organization data for layout building
        skill_organization: dict[str, dict[str, list[Skill]]] = {}

        # Create a field for each skill
        for skill in skills:
            field_name = f"skill_{skill.id}"

            # Check if profile already has this skill
            existing_skill_profile = None
            if self.profile:
                try:
                    existing_skill_profile = SkillProfile.objects.get(
                        profile=self.profile, skill=skill
                    )
                except SkillProfile.DoesNotExist:
                    pass

            # Set initial value if user already has this skill
            initial_value = (
                existing_skill_profile.skill_level.id
                if existing_skill_profile
                else None
            )

            # Organize skills by competency hierarchy for layout
            parent_name = (
                skill.competency.competency_domain.name
                if skill.competency.competency_domain
                else "No Parent"
            )

            if parent_name not in skill_organization:
                skill_organization[parent_name] = {}

            if skill.competency.name not in skill_organization[parent_name]:
                skill_organization[parent_name][skill.competency.name] = []

            skill_organization[parent_name][skill.competency.name].append(skill)

            self.fields[field_name] = forms.ChoiceField(
                choices=[("", "--- Select Level ---"), *skill_level_choices],
                required=False,
                initial=initial_value,
                label="Skill Level",
                widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
            )

        # Set up crispy forms helper
        self.helper = FormHelper()
        self.helper.form_method = "post"

        # Build the layout structure
        layout_elements = []

        for competency_domain, competencies in skill_organization.items():
            # Add parent competency heading
            parent_heading = (
                f'<h2 class="card-title text-primary mt-5">{competency_domain}</h2>'
            )
            parent_div = Div(
                HTML(parent_heading), css_class="mb-5 competency-domain-container"
            )

            competency_elements = []
            for competency, skills_list in competencies.items():
                # Add competency heading
                competency_heading = f'<h3 class="h4">{competency}</h3>'

                # Outer card div
                competency_div = Div(css_class="mt-5 card rounded-1 competency-card")

                # Card body div with heading and table
                card_body_div = Div(css_class="card-body")

                # Add competency heading inside card body
                card_body_div.append(HTML(competency_heading))

                # Build the table for skills
                table_html = """
                <table class="table mt-2">
                    <thead>
                        <tr>
                            <th scope="col">Skill</th>
                            <th scope="col">Description</th>
                            <th scope="col">Your Level</th>
                        </tr>
                    </thead>
                    <tbody>
                """
                for skill in skills_list:
                    field = f"form.skill_{skill.id}"
                    table_html += f"""
                        <tr class="skill-item">
                            <td class="fw-semibold">
                                <label for="{{{{ {field}.id_for_label }}}}">
                                    {skill.name}
                                </label>
                            </td>
                            <td>{skill.description}</td>
                            <td>{{{{ {field} }}}}</td>
                        </tr>
                    """
                table_html += """
                    </tbody>
                </table>
                """

                # Append table to card body
                card_body_div.append(HTML(table_html))

                # Add a submit button for this competency
                competency_submit = Div(
                    Submit(
                        f"submit_{competency.replace(' ', '_')}",
                        "Save",
                        css_class="btn btn-primary mt-3",
                    ),
                    css_class="mt-3",
                )
                card_body_div.append(competency_submit)

                # Append card body to the card
                competency_div.append(card_body_div)

                # Add the competency div to elements
                competency_elements.append(competency_div)

            parent_div.extend(competency_elements)

            layout_elements.append(parent_div)

        # Add submit button
        cancel_link = (
            "<a href=\"{% url 'profile' %}\" "
            'class="btn btn-secondary btn-lg ms-2">Cancel</a>'
        )
        layout_elements.append(
            Div(
                Submit(
                    "submit",
                    "Save All Skill Assessments",
                    css_class="btn btn-primary btn-lg",
                ),
                HTML(cancel_link),
                css_class="mt-4 pt-3 border-top",
            )
        )

        self.helper.layout = Layout(*layout_elements)

    def save(self, profile: Profile) -> tuple[list[SkillProfile], list[SkillProfile]]:
        """Save the form data as SkillProfile instances."""
        created_skills = []
        updated_skills = []

        for field_name, skill_level_id in self.cleaned_data.items():
            if field_name.startswith("skill_") and skill_level_id:
                skill_id = int(field_name.replace("skill_", ""))
                skill = Skill.objects.get(id=skill_id)
                skill_level = SkillLevel.objects.get(id=skill_level_id)

                # Check if SkillProfile already exists
                skill_profile, created = SkillProfile.objects.get_or_create(
                    profile=profile, skill=skill, defaults={"skill_level": skill_level}
                )

                if not created:
                    # Update existing SkillProfile
                    skill_profile.skill_level = skill_level
                    skill_profile.save()
                    updated_skills.append(skill_profile)
                else:
                    created_skills.append(skill_profile)

        return created_skills, updated_skills
