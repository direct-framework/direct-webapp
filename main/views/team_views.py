"""Views for teams and team membership."""

from http import HTTPStatus
from json import dumps
from typing import TYPE_CHECKING, Any, cast

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.generic import DetailView, FormView, TemplateView, View
from guardian.mixins import PermissionRequiredMixin

from ..forms import TeamCreateForm
from ..models import SkillLevel, Team, TeamMembership
from ..tables import TeamMembershipTable
from ..team_services import (
    accept_invitation,
    aggregate_team_skill_profile,
    change_member_role,
    generate_invitation_token,
    resolve_invitation_token,
)
from .account_views import AuthenticatedHttpRequest, TermsAcceptedMixin

if TYPE_CHECKING:
    from ..models import User as UserType


class TeamCreateView(TermsAcceptedMixin, FormView[TeamCreateForm]):
    """Let a signed-in user create a team and become its first manager."""

    request: AuthenticatedHttpRequest
    form_class = TeamCreateForm
    template_name = "main/team-create-form.html"

    def form_valid(self, form: TeamCreateForm) -> HttpResponse:
        """Create the team and take its manager to the team page."""
        team = form.create_for(self.request.user)
        if team is None:
            return self.form_invalid(form)
        return redirect("team-detail", slug=team.slug)


class TeamDetailView(TermsAcceptedMixin, PermissionRequiredMixin, DetailView[Team]):
    """Show a team to its members."""

    model = Team
    request: AuthenticatedHttpRequest
    template_name = "main/team-detail.html"
    login_url: str
    permission_required = "main.view_team"
    return_404 = True

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """Add the team, its roster, manager actions and aggregate skill profile."""
        context = super().get_context_data(**kwargs)
        can_manage_members = self.request.user.has_perm(
            "main.manage_team_members", self.object
        )
        context["can_manage_members"] = can_manage_members
        memberships = self.object.members.select_related("user")
        context["membership_table"] = TeamMembershipTable(
            memberships, request=self.request, can_manage=can_manage_members
        )
        aggregate = aggregate_team_skill_profile(team=self.object)
        context["has_aggregate"] = bool(aggregate)
        context["chart_data"] = dumps(
            [{"user_id": "team", "skill_profile_data": aggregate}]
        )
        context["skill_levels"] = dumps(
            list(SkillLevel.objects.values("level", "name"))
        )
        return context


class TeamManagerRequiredMixin(TermsAcceptedMixin, PermissionRequiredMixin):
    """Restrict a view to people who can manage the team named in its URL.

    Everyone else gets a 404, so the view does not reveal whether a team exists.
    """

    kwargs: dict[str, Any]
    login_url: str
    permission_required = "main.manage_team_members"
    accept_global_perms = False
    return_404 = True
    team: Team

    def get_permission_object(self) -> Team:
        """Return the team whose manager permission is required."""
        self.team = get_object_or_404(Team, slug=self.kwargs["team_slug"])
        return self.team


class TeamInvitationLinkView(TeamManagerRequiredMixin, TemplateView):
    """Let team managers generate links to share outside the application."""

    request: AuthenticatedHttpRequest
    template_name = "main/team_invitation_link.html"

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """Add the managed team and any generated link to the template context."""
        context = super().get_context_data(**kwargs)
        context["team"] = self.team
        return context

    def post(self, request: HttpRequest, team_slug: str) -> HttpResponse:
        """Generate and display a signed team link without storing it."""
        try:
            token = generate_invitation_token(
                team=self.team, invited_by=cast("UserType", request.user)
            )
        except ValidationError as exc:
            raise Http404 from exc
        invitation_url = request.build_absolute_uri(
            reverse(
                "team-invitation-accept",
                kwargs={"team_slug": self.team.slug, "token": token},
            )
        )
        return self.render_to_response(
            self.get_context_data(invitation_url=invitation_url)
        )


class TeamMemberRoleView(TeamManagerRequiredMixin, View):
    """Let team managers make a member a manager or remove that role."""

    request: AuthenticatedHttpRequest

    def post(
        self, request: HttpRequest, team_slug: str, membership_id: int
    ) -> HttpResponse:
        """Apply the requested role and report the outcome on the team page.

        The form names the role it wants instead of asking to switch it, so a
        repeated or out-of-date request cannot undo a change by accident.
        """
        membership = get_object_or_404(
            self.team.members.select_related("user"), pk=membership_id
        )
        wanted_role = request.POST.get("manager")
        if wanted_role not in {"true", "false"}:
            return HttpResponseBadRequest()
        is_manager = wanted_role == "true"
        try:
            change_member_role(
                team=self.team,
                actor=self.request.user,
                member=membership.user,
                is_manager=is_manager,
            )
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(
                request, self._success_message(membership.user, is_manager)
            )
        return redirect("team-detail", slug=self.team.slug)

    def _success_message(self, member: "UserType", is_manager: bool) -> str:
        """Describe the change, speaking directly to someone who demoted themselves."""
        name = member.get_full_name() or member.username
        if is_manager:
            return f"{name} is now a manager."
        if member == self.request.user:
            return "You are no longer a manager of this team."
        return f"{name} is no longer a manager."


class TeamStepDownView(TeamManagerRequiredMixin, TemplateView):
    """Ask a manager to confirm before they remove their own manager role.

    The page only displays. Its form posts to `TeamMemberRoleView`, so role
    changes and their messages are handled in one place.
    """

    request: AuthenticatedHttpRequest
    template_name = "main/team-step-down.html"

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """Add the team and the viewer's own manager membership."""
        context = super().get_context_data(**kwargs)
        context["team"] = self.team
        # A superuser passes the permission check without being a manager of
        # this team, so they have no manager role here to remove.
        context["membership"] = get_object_or_404(
            TeamMembership, team=self.team, user=self.request.user, manager=True
        )
        return context


class TeamInvitationAcceptView(TermsAcceptedMixin, TemplateView):
    """Show and accept a signed invitation link for the signed-in user."""

    request: AuthenticatedHttpRequest
    template_name = "main/team_invitation_accept.html"
    invalid_template_name = "main/team_invitation_invalid.html"
    team: Team

    def _invalid_link_response(self, request: HttpRequest) -> HttpResponse:
        """Render the recovery instruction for expired or invalid links."""
        return render(
            request,
            self.invalid_template_name,
            status=HTTPStatus.BAD_REQUEST,
        )

    def get(self, request: HttpRequest, team_slug: str, token: str) -> HttpResponse:
        """Show team details and require a separate POST to join."""
        try:
            self.team = resolve_invitation_token(token=token)
        except ValidationError:
            return self._invalid_link_response(request)
        if self.team.slug != team_slug:
            return self._invalid_link_response(request)
        return self.render_to_response(
            self.get_context_data(
                team=self.team,
                already_member=TeamMembership.objects.filter(
                    team=self.team, user=cast("UserType", request.user)
                ).exists(),
                accepted=False,
            )
        )

    def post(self, request: HttpRequest, team_slug: str, token: str) -> HttpResponse:
        """Create regular membership only after explicit acceptance."""
        try:
            team, created = accept_invitation(
                token=token,
                team_slug=team_slug,
                user=cast("UserType", request.user),
            )
        except ValidationError:
            return self._invalid_link_response(request)
        return self.render_to_response(
            self.get_context_data(
                team=team,
                already_member=not created,
                accepted=created,
            )
        )
