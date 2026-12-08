"""Tables module for the main app."""

from collections.abc import Iterable
from typing import TYPE_CHECKING

import django_tables2 as tables
from django.db.models.query import QuerySet
from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import SafeString, mark_safe

from .models import (
    LearningResource,
    Provider,
    Skill,
    TeamMembership,
    ToolLanguageMethodology,
    User,
)

if TYPE_CHECKING:  # pragma: no cover
    from django.db.models.fields.related_descriptors import ManyRelatedManager


external_link_html = (
    '<a href="{}" target="_blank" rel="noopener noreferrer" '
    'class="fw-semibold">'
    '{}<i class="fa-solid fa-arrow-up-right-from-square ms-1" '
    'aria-hidden="true"></i></a>'
)
badge_html = '<span class="badge bg-secondary">{}</span>'


def _render_skills(qs: QuerySet[Skill]) -> SafeString:
    """Helper function for rendering a list of skills.

    Each skill is rendered as a button linking to its detail page.
    """
    skill_link_html = (
        '<a href="{}" class="btn btn-outline-primary rounded-pill btn-sm">{}</a>'
    )
    return mark_safe(
        " ".join(
            format_html(
                skill_link_html,
                reverse("skill_detail", args=(skill.slug,)),
                skill.name,
            )
            for skill in qs
        )
    )


def render_provider(provider: Provider | None) -> SafeString:
    """Helper function for rendering a provider as a button link to its detail page."""
    if provider is None:
        return mark_safe("")

    provider_link_html = (
        '<a href="{}" class="btn btn-outline-secondary rounded-pill btn-sm">{}</a>'
    )

    return format_html(
        provider_link_html,
        reverse("learning_provider_detail", args=(provider.slug,)),
        provider.name,
    )


class ProviderTable(tables.Table):
    """Table class for the Learning Provider model."""

    class Meta:
        """Meta options for the ProviderTable."""

        model = Provider
        fields = ("name", "description", "url")
        order_by = "name"

    def render_name(self, value: str, record: Provider) -> SafeString:
        """Link the provider name to its detail page."""
        return render_provider(record)

    def render_description(self, value: str) -> SafeString:
        """Render the description field."""
        return mark_safe(value)

    def render_url(self, value: str | None) -> SafeString:
        """Render the provider URL as an external link."""
        if not value:
            return mark_safe("")

        return format_html(external_link_html, value, "Visit website")


class LearningResourceTable(tables.Table):
    """Table class for the LearningResources model."""

    skill_set = tables.ManyToManyColumn(verbose_name="Skills")

    class Meta:
        """Meta options for the LearningResourcesTable."""

        model = LearningResource
        fields = ("name", "description", "language", "provider", "skill_set")
        order_by = "name"

    def render_name(self, value: str, record: LearningResource) -> SafeString:
        """Include the URL in the name."""
        return format_html(external_link_html, record.url, value)

    def render_description(self, value: str) -> SafeString:
        """Render the description field."""
        return mark_safe(value)

    def render_language(self, value: str) -> SafeString:
        """Render the language field as a badge."""
        return mark_safe(
            " ".join(format_html(badge_html, val.strip()) for val in value.split(","))
        )

    def render_provider(
        self, value: Provider | None, record: LearningResource
    ) -> SafeString:
        """Render the learning resource's provider as button link to its detail page."""
        return render_provider(value)

    def render_skill_set(self, value: "ManyRelatedManager[Skill]") -> SafeString:
        """Include the relevant skills as button links."""
        return _render_skills(value.all())


class ToolLanguageMethodologyTable(tables.Table):
    """Table class for the ToolLanguageMethodology model."""

    skill_set = tables.ManyToManyColumn(verbose_name="Skills")

    class Meta:
        """Meta options for the ToolLanguageMethodologyTable."""

        model = ToolLanguageMethodology
        fields = ("name", "description", "kind")
        order_by = "name"

    def render_name(self, value: str, record: ToolLanguageMethodology) -> SafeString:
        """Include the URL in the name."""
        return format_html(external_link_html, record.url, value)

    def render_kind(self, value: str) -> SafeString:
        """Render the kind field as a badge."""
        return format_html(badge_html, value)

    def render_skill_set(self, value: "ManyRelatedManager[Skill]") -> SafeString:
        """Include the relevant skills as button links."""
        return _render_skills(value.all())


class TeamMembershipTable(tables.Table):
    """Table class for a team's roster."""

    name = tables.Column(accessor="user", verbose_name="Name", orderable=False)
    role = tables.Column(accessor="manager", verbose_name="Role", orderable=False)
    actions = tables.TemplateColumn(
        template_name="main/snippets/team-membership-actions.html",
        verbose_name="Actions",
        orderable=False,
    )

    class Meta:
        """Meta options for the TeamMembershipTable."""

        model = TeamMembership
        fields = ("name", "role", "actions")

    def __init__(
        self,
        data: Iterable[TeamMembership],
        *,
        team_slug: str,
        current_user_id: int,
        sole_manager_id: int | None,
        can_manage_members: bool,
    ) -> None:
        """Sort members by the same name shown in the table."""
        self.team_slug = team_slug
        self.current_user_id = current_user_id
        self.sole_manager_id = sole_manager_id
        super().__init__(
            sorted(
                data,
                key=lambda membership: self._display_name(membership.user).casefold(),
            )
        )
        if not can_manage_members:
            self.columns.hide("actions")

    @staticmethod
    def _display_name(user: User) -> str:
        return user.get_full_name() or user.username

    def render_name(self, value: User) -> str:
        """Show the member's full name, or username when they have no full name."""
        return self._display_name(value)

    def render_role(self, value: bool) -> SafeString:
        """Show whether the member is a manager or regular member."""
        label = "Manager" if value else "Member"
        colour = "primary" if value else "secondary"
        return format_html('<span class="badge bg-{}">{}</span>', colour, label)
