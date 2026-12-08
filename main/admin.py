"""Admin module for the main app."""

import json
from collections.abc import Sequence
from typing import Any, TypeVar

from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Model, Q, QuerySet
from django.forms import ModelForm, Widget
from django.forms.models import BaseInlineFormSet
from django.http import HttpRequest
from django.utils.html import format_html
from django.utils.safestring import SafeString
from guardian.admin import GuardedModelAdmin
from import_export.admin import ImportExportModelAdmin
from import_export.formats import base_formats
from tablib import Dataset

from .io_resources import (
    CompetencyDomainResource,
    CompetencyResource,
    EventResource,
    LearningResourceResource,
    ProviderResource,
    RoleResource,
    RoleTitleResource,
    SkillLevelResource,
    SkillResource,
    ToolLanguageMethodologyResource,
)
from .models import (
    Competency,
    CompetencyDomain,
    Event,
    LearningResource,
    Profile,
    Provider,
    Role,
    RoleTitle,
    Skill,
    SkillLevel,
    SkillProfile,
    Team,
    TeamMembership,
    ToolLanguageMethodology,
    User,
)


class IndentedJSON(base_formats.JSON):
    """Export JSON with indentation while retaining the standard serialization."""

    def export_data(self, dataset: Dataset, **kwargs: Any) -> str:
        """Return the JSON export formatted with two-space indentation."""
        data = super().export_data(dataset, **kwargs)
        return json.dumps(json.loads(data), indent=2, ensure_ascii=False)


_ModelT = TypeVar("_ModelT", bound=Model)


class IndentedJSONImportExportModelAdmin(ImportExportModelAdmin[_ModelT]):
    """Use indented JSON for admin downloads."""

    @property
    def export_formats(self) -> list[type[base_formats.Format]]:
        """Replace the standard JSON export format with the indented version."""
        return [
            IndentedJSON if file_format is base_formats.JSON else file_format
            for file_format in super().export_formats
        ]


@admin.register(User)
class CustomUserAdmin(UserAdmin[User]):
    """Override the UserAdmin to display extra fields."""

    list_display = (*UserAdmin.list_display, "is_active", "agreed_to_tos")  # type: ignore[misc]
    list_filter = (*UserAdmin.list_filter, "agreed_to_tos")
    fieldsets = (  # type: ignore[misc]
        *UserAdmin.fieldsets,
        (("Terms and Conditions"), {"fields": ("agreed_to_tos", "date_agreed")}),
    )
    readonly_fields = ("agreed_to_tos", "date_agreed")

    def get_deleted_objects(
        self, objs: Sequence[User] | QuerySet[User], request: HttpRequest
    ) -> tuple[list[str], dict[str, int], set[str], list[str]]:
        """Show protected team memberships when deleting a last manager."""
        deleted_objects, model_count, perms_needed, protected = (
            super().get_deleted_objects(objs, request)
        )
        deleting_user_ids = [user.pk for user in objs]
        for membership in (
            TeamMembership.objects.filter(user_id__in=deleting_user_ids, manager=True)
            .select_related("team")
            .only("pk", "team__name", "team_id")
        ):
            has_other_manager = (
                TeamMembership.objects.filter(team_id=membership.team_id, manager=True)
                .exclude(user_id__in=deleting_user_ids)
                .exists()
            )
            if not has_other_manager:
                protected.append(f"{membership.team} must retain at least one manager.")
        return deleted_objects, model_count, perms_needed, protected


class CompetencyInline(admin.TabularInline[Competency, CompetencyDomain]):
    """Inline admin class for the Competency model."""

    model = Competency
    extra = 0
    show_change_link = True
    exclude = ("slug",)
    verbose_name = "Competency"
    verbose_name_plural = "Competencies"


class SkillInline(admin.TabularInline[Skill, Competency]):
    """Inline admin class for the Skill model."""

    model = Skill
    extra = 0


@admin.register(Competency)
class CompetencyAdmin(IndentedJSONImportExportModelAdmin[Competency]):
    """Admin class for the Competency model."""

    list_display = ("name", "competency_domain")
    search_fields = ("name", "description")
    list_filter = ("competency_domain",)
    ordering = ("competency_domain", "name")
    inlines = (SkillInline,)
    resource_classes = (CompetencyResource,)

    def get_deleted_objects(
        self, objs: Sequence[Competency] | QuerySet[Competency], request: HttpRequest
    ) -> tuple[list[str], dict[str, int], set[str], list[str]]:
        """Supplement Django's cascade preview with affected Roles."""
        deleted_objects, model_count, perms_needed, protected = (
            super().get_deleted_objects(objs, request)
        )
        competency_ids = [obj.pk for obj in objs]
        role_names = (
            Role.objects.filter(competencies__pk__in=competency_ids)
            .distinct()
            .values_list("name", flat=True)
        )
        for role_name in role_names:
            deleted_objects.append(f"Role mapping affected: {role_name}")
        skill_ids = Skill.objects.filter(competency_id__in=competency_ids).values_list(
            "pk", flat=True
        )
        assessment_count = SkillProfile.objects.filter(skill_id__in=skill_ids).count()
        if assessment_count:
            deleted_objects.append(
                f"{assessment_count} personal/example SkillProfile entries "
                "will be deleted."
            )
        return deleted_objects, model_count, perms_needed, protected


@admin.register(CompetencyDomain)
class CompetencyDomainAdmin(IndentedJSONImportExportModelAdmin[CompetencyDomain]):
    """Admin class for the CompetencyDomain model."""

    list_display = ("name",)
    search_fields = ("name", "description")
    inlines = (CompetencyInline,)
    resource_classes = (CompetencyDomainResource,)

    def get_deleted_objects(
        self,
        objs: Sequence[CompetencyDomain] | QuerySet[CompetencyDomain],
        request: HttpRequest,
    ) -> tuple[list[str], dict[str, int], set[str], list[str]]:
        """Supplement Django's cascade preview with affected Roles."""
        deleted_objects, model_count, perms_needed, protected = (
            super().get_deleted_objects(objs, request)
        )
        domain_ids = [obj.pk for obj in objs]
        role_names = (
            Role.objects.filter(
                Q(primary_competency_domain_id__in=domain_ids)
                | Q(secondary_competency_domains__pk__in=domain_ids)
                | Q(competencies__competency_domain_id__in=domain_ids)
            )
            .distinct()
            .values_list("name", flat=True)
        )
        for role_name in role_names:
            deleted_objects.append(f"Role domain mapping affected: {role_name}")
        competency_ids = Competency.objects.filter(
            competency_domain_id__in=domain_ids
        ).values_list("pk", flat=True)
        skill_ids = Skill.objects.filter(competency_id__in=competency_ids).values_list(
            "pk", flat=True
        )
        assessment_count = SkillProfile.objects.filter(skill_id__in=skill_ids).count()
        if assessment_count:
            deleted_objects.append(
                f"{assessment_count} personal/example SkillProfile entries "
                "will be deleted."
            )
        return deleted_objects, model_count, perms_needed, protected


class LearningResourceInline(admin.TabularInline[LearningResource, Provider]):
    """Inline admin class for the LearningResource model."""

    model = LearningResource
    extra = 0
    show_change_link = True
    exclude = ("slug",)


@admin.register(Provider)
class ProviderAdmin(IndentedJSONImportExportModelAdmin[Provider]):
    """Admin class for The Provider model."""

    list_display = ("name", "url", "ror")
    search_fields = ("name",)
    inlines = (LearningResourceInline,)
    resource_classes = (ProviderResource,)


class ToolInline(admin.TabularInline[ToolLanguageMethodology, LearningResource]):
    """Inline admin class for the Tool model."""

    model = ToolLanguageMethodology.learning_resources.through  # type: ignore[assignment]
    extra = 0
    verbose_name = "Tool, Methodology, Behaviour or Language"
    verbose_name_plural = "Tools, Methodologies, Behaviours and Languages"


@admin.register(LearningResource)
class LearningResourceAdmin(IndentedJSONImportExportModelAdmin[LearningResource]):
    """Admin class for The LearningResource model."""

    list_display = ("name", "get_language_display", "url", "provider")
    search_fields = ("name",)
    inlines = (ToolInline,)
    resource_classes = (LearningResourceResource,)

    @admin.display(description="language", ordering="language")
    def get_language_display(self, obj: LearningResource) -> Any:
        """Enable displaying multiple languages in the list display."""
        return obj.get_language_display()


@admin.register(ToolLanguageMethodology)
class ToolAdmin(IndentedJSONImportExportModelAdmin[ToolLanguageMethodology]):
    """Admin class for The Tool model."""

    filter_horizontal = ("learning_resources",)
    list_display = ("name", "kind", "url")
    search_fields = ("name",)
    list_filter = ("kind",)
    resource_classes = (ToolLanguageMethodologyResource,)


@admin.register(Skill)
class SkillAdmin(IndentedJSONImportExportModelAdmin[Skill]):
    """Admin class for the Skill model."""

    filter_horizontal = ("learning_resources", "related_skills", "tools")
    list_display = ("name", "competency", "competency__competency_domain")
    search_fields = ("name", "description")
    list_filter = ("competency__competency_domain", "competency")
    ordering = ("competency__competency_domain", "competency", "name")
    resource_classes = (SkillResource,)

    def get_deleted_objects(
        self, objs: Sequence[Skill] | QuerySet[Skill], request: HttpRequest
    ) -> tuple[list[str], dict[str, int], set[str], list[str]]:
        """Supplement Django's cascade preview with Role relevance."""
        deleted_objects, model_count, perms_needed, protected = (
            super().get_deleted_objects(objs, request)
        )
        skill_ids = [obj.pk for obj in objs]
        role_names = (
            Role.objects.filter(competencies__skill__pk__in=skill_ids)
            .distinct()
            .values_list("name", flat=True)
        )
        for role_name in role_names:
            deleted_objects.append(f"Role competency relevance affected: {role_name}")
        assessment_count = SkillProfile.objects.filter(skill_id__in=skill_ids).count()
        if assessment_count:
            deleted_objects.append(
                f"{assessment_count} personal/example SkillProfile entries "
                "will be deleted."
            )
        return deleted_objects, model_count, perms_needed, protected


@admin.register(SkillLevel)
class SkillLevelAdmin(IndentedJSONImportExportModelAdmin[SkillLevel]):
    """Admin class for The SkillLevel model."""

    list_display = ("name", "level")
    search_fields = ("name",)
    resource_classes = (SkillLevelResource,)


@admin.register(Event)
class EventAdmin(IndentedJSONImportExportModelAdmin[Event]):
    """Admin class for the Event model."""

    list_display = ("title", "start_date", "end_date", "location")
    search_fields = ("title", "description", "contributors")
    ordering = ("-start_date",)
    resource_classes = (EventResource,)


class SkillProfileInline(admin.TabularInline[SkillProfile, Profile]):
    """Inline admin class for the SkillProfile model."""

    model = SkillProfile
    extra = 1


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin[Profile]):
    """Admin class for the Profile model."""

    fields = (
        "user",
        "user_first_name",
        "user_last_name",
        "user_email",
        "user_is_active",
    )
    list_display = (
        "user",
        "user__first_name",
        "user__last_name",
        "user__email",
        "user__is_active",
    )
    search_fields = (
        "user__username",
        "user__first_name",
        "user__last_name",
        "user__email",
        "user__is_active",
    )
    list_filter = ("user__is_active",)
    readonly_fields = fields
    inlines = (SkillProfileInline,)

    @admin.display(description="First name", ordering="user__first_name")
    def user_first_name(self, obj: Profile) -> str:
        """Render user first name in the detail/edit view."""
        if obj.user is None:
            return ""
        return obj.user.first_name

    @admin.display(description="Last name", ordering="user__last_name")
    def user_last_name(self, obj: Profile) -> str:
        """Render user last name in the detail/edit view."""
        if obj.user is None:
            return ""
        return obj.user.last_name

    @admin.display(description="Email", ordering="user__email")
    def user_email(self, obj: Profile) -> str:
        """Render user email in the detail/edit view."""
        if obj.user is None:
            return ""
        return obj.user.email

    @admin.display(description="Active", boolean=True, ordering="user__is_active")
    def user_is_active(self, obj: Profile) -> bool:
        """Render user is_active status in the detail/edit view."""
        if obj.user is None:
            return False
        return obj.user.is_active

    def has_delete_permission(
        self, request: HttpRequest, obj: Profile | None = None
    ) -> bool:
        """Prevent direct deletion of Profiles with associated users."""
        # Show checkboxes for bulk-deletion
        if obj is None:
            return True
        # Allow deletion via the User admin page and when there is no related user
        if "user" in request.path or obj.user is None:
            return True
        return False


class TeamMembershipInlineFormSet(
    BaseInlineFormSet[TeamMembership, Team, ModelForm[TeamMembership]]
):
    """Keep each team manager-editable through admin membership changes."""

    class ReadOnlyUserWidget(Widget):
        """Render an existing member's name as plain, non-editable text."""

        def __init__(self, display_name: str) -> None:
            """Set the text displayed for the existing member."""
            super().__init__()
            self.display_name = display_name

        def render(
            self,
            name: str,
            value: Any,
            attrs: dict[str, Any] | None = None,
            renderer: Any = None,
        ) -> SafeString:
            """Render the member name without an interactive control."""
            return format_html('<div class="readonly">{}</div>', self.display_name)

    def add_fields(self, form: ModelForm[TeamMembership], index: int | None) -> None:
        """Keep existing membership identities fixed while allowing new members."""
        super().add_fields(form, index)
        if form.instance.pk is not None:
            form.fields["user"].disabled = True
            form.fields["user"].widget = self.ReadOnlyUserWidget(
                display_name=str(form.instance.user)
            )

    def clean(self) -> None:
        """Reject inline edits that would leave a team without a manager."""
        super().clean()
        if any(self.errors):
            return
        if not any(
            form.cleaned_data.get("manager")
            for form in self.forms
            if form.cleaned_data and not form.cleaned_data.get("DELETE", False)
        ):
            raise ValidationError("A team must retain at least one manager.")


class TeamMembershipInline(admin.TabularInline[TeamMembership, Team]):
    """Inline admin class for the Competency model."""

    model = TeamMembership
    formset = TeamMembershipInlineFormSet
    extra = 0
    show_change_link = False
    verbose_name = "Team Member"


@admin.register(Team)
class TeamAdmin(GuardedModelAdmin):
    """Admin class for the Team model."""

    list_display = ("name", "description")
    search_fields = ("name", "description")
    inlines = (TeamMembershipInline,)

    @transaction.atomic
    def save_formset(
        self,
        request: HttpRequest,
        form: ModelForm[Team],
        formset: BaseInlineFormSet[TeamMembership, Team, ModelForm[TeamMembership]],
        change: bool,
    ) -> None:
        """Apply new or promoted managers before demotions and removals."""
        memberships = formset.save(commit=False)
        for membership in memberships:
            if membership.manager:
                membership.save()
        for membership in memberships:
            if not membership.manager:
                membership.save()
        for membership in formset.deleted_objects:
            membership.delete()
        formset.save_m2m()


class RoleForm(ModelForm[Role]):
    """Validate independent Role domain mappings."""

    class Meta:
        """Configure the Role admin form fields."""

        model = Role
        fields = "__all__"

    def clean(self) -> dict[str, Any]:
        """Reject a secondary domain identical to the primary domain."""
        cleaned_data = super().clean()
        if cleaned_data is None:
            return {}
        primary = cleaned_data.get("primary_competency_domain")
        secondary = cleaned_data.get("secondary_competency_domains")
        if primary is not None and secondary is not None:
            try:
                Role.validate_secondary_domains(
                    primary.pk, {domain.pk for domain in secondary}
                )
            except ValidationError as error:
                self.add_error("secondary_competency_domains", error)
        return cleaned_data


class RoleTitleInlineFormSet(BaseInlineFormSet[Model, Role, ModelForm[Model]]):
    """Protect the Role's current name when editing its title links."""

    def clean(self) -> None:
        """Reject deleting or replacing the current-name title."""
        super().clean()
        if any(self.errors):
            return
        canonical_id = (
            RoleTitle.objects.filter(name=self.instance.name)
            .values_list("pk", flat=True)
            .first()
        )
        if canonical_id is None:
            return
        for form in self.forms:
            if form.initial.get("roletitle") != canonical_id:
                continue
            title = form.cleaned_data.get("roletitle")
            if (
                form.cleaned_data.get("DELETE")
                or title is None
                or title.pk != canonical_id
            ):
                raise ValidationError("A Role must retain its current name as a title.")


class RoleTitleInline(admin.TabularInline[Model, Role]):
    """Manage a Role's shared titles."""

    model = Role.alternative_names.through
    formset = RoleTitleInlineFormSet
    extra = 1
    verbose_name = "Role title"
    verbose_name_plural = "Role titles"


@admin.register(Role)
class RoleAdmin(IndentedJSONImportExportModelAdmin[Role]):
    """Admin class for Role catalogue entries."""

    list_display = ("name", "primary_competency_domain")
    search_fields = ("name", "alternative_names__name", "description")
    list_filter = ("primary_competency_domain", "secondary_competency_domains")
    filter_horizontal = ("secondary_competency_domains", "competencies")
    resource_classes = (RoleResource,)
    form = RoleForm
    exclude = ("alternative_names",)
    inlines = (RoleTitleInline,)

    def save_related(
        self,
        request: HttpRequest,
        form: ModelForm[Role],
        formsets: Sequence[Any],
        change: bool,
    ) -> None:
        """Save mappings and warn when the curated set is empty."""
        super().save_related(request, form, formsets, change)
        if not form.instance.competencies.exists():
            self.message_user(
                request,
                "This Role has no Competencies.",
                level=messages.WARNING,
            )
        if not form.instance.secondary_competency_domains.exists():
            self.message_user(
                request,
                "This Role has no Secondary Competency Domains.",
                level=messages.WARNING,
            )


@admin.register(RoleTitle)
class RoleTitleAdmin(IndentedJSONImportExportModelAdmin[RoleTitle]):
    """Admin class for Role catalogue entries."""

    list_display = ("name",)
    search_fields = ("name",)
    resource_classes = (RoleTitleResource,)
