"""Views for teams and team membership."""

from http import HTTPStatus
from json import dumps
from typing import TYPE_CHECKING, Any, cast

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View
from django.views.generic import DetailView, FormView, TemplateView
from guardian.mixins import PermissionRequiredMixin

from ..forms import TeamCreateForm
from ..models import SkillLevel, Team, TeamMembership
from ..tables import TeamMembershipTable
from ..team_services import (
    accept_invitation,
    aggregate_team_skill_profile,
    change_member_role,
    delete_team,
    generate_invitation_token,
    leave_team,
    remove_member,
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
        """Add the team, its roster, member actions and aggregate skill profile."""
        context = super().get_context_data(**kwargs)
        memberships = list(self.object.members.select_related("user"))
        manager_ids = [
            membership.user_id for membership in memberships if membership.manager
        ]
        can_manage_members = self.request.user.has_perm(
            "main.manage_team_members", self.object
        )
        context["membership_table"] = TeamMembershipTable(
            memberships,
            team_slug=self.object.slug,
            current_user_id=self.request.user.pk,
            sole_manager_id=manager_ids[0] if len(manager_ids) == 1 else None,
            can_manage_members=can_manage_members,
        )
        context["can_manage_members"] = can_manage_members
        context["can_remove_members"] = (
            can_manage_members and self.request.user.pk in manager_ids
        )
        context["can_delete_team"] = (
            self.request.user.pk in manager_ids
            and self.request.user.has_perm("main.delete_team", self.object)
        )
        context["is_member"] = any(
            membership.user_id == self.request.user.pk for membership in memberships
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


class TeamManagerRoleConfirmationView(
    TermsAcceptedMixin, PermissionRequiredMixin, TemplateView
):
    """Ask a manager to confirm before removing their own manager role."""

    request: AuthenticatedHttpRequest
    template_name = "main/team_manager_role_confirmation.html"
    login_url: str
    permission_required = "main.manage_team_members"
    return_404 = True
    team: Team

    def get_permission_object(self) -> Team:
        """Return the team whose manager permission is required."""
        self.team = get_object_or_404(Team, slug=self.kwargs["team_slug"])
        return self.team

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """Add the signed-in manager's membership to the confirmation page."""
        context = super().get_context_data(**kwargs)
        context["team"] = self.team
        context["membership"] = get_object_or_404(
            TeamMembership,
            team=self.team,
            user=self.request.user,
            manager=True,
        )
        return context


class TeamLeaveView(TermsAcceptedMixin, TemplateView):
    """Let a team member confirm that they want to leave a team."""

    request: AuthenticatedHttpRequest
    template_name = "main/team_leave_confirmation.html"

    def _get_membership(self) -> TeamMembership:
        """Return the signed-in user's membership, or 404 if they are not a member.

        Superusers can view every team, but they can only leave a team they
        belong to, so this checks membership rather than the view permission.
        """
        return get_object_or_404(
            TeamMembership.objects.select_related("team"),
            team__slug=self.kwargs["team_slug"],
            user=self.request.user,
        )

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """Add the team and whether the person is its only manager."""
        context = super().get_context_data(**kwargs)
        membership = self._get_membership()
        context["team"] = membership.team
        context["is_manager"] = membership.manager
        context["is_last_manager"] = membership.is_last_manager()
        return context

    def post(self, request: AuthenticatedHttpRequest, team_slug: str) -> HttpResponse:
        """End the membership and return the person to My Teams."""
        team = self._get_membership().team
        try:
            leave_team(team=team, user=cast("UserType", request.user))
        except (Team.DoesNotExist, TeamMembership.DoesNotExist) as exc:
            # The team or membership was removed after the lookup above.
            raise Http404 from exc
        except ValidationError:
            messages.error(
                request,
                "You are the only manager of this team. "
                "Make another member a manager before you leave.",
            )
            return redirect("team-detail", slug=team.slug)
        messages.success(request, f"You have left {team.name}.")
        return redirect("my_teams")


class TeamDeleteView(TermsAcceptedMixin, PermissionRequiredMixin, TemplateView):
    """Let a team manager confirm permanent deletion of a team."""

    request: AuthenticatedHttpRequest
    template_name = "main/team_delete_confirmation.html"
    login_url: str
    permission_required = "main.delete_team"
    accept_global_perms = False
    return_404 = True
    team: Team

    def get_permission_object(self) -> Team:
        """Return the team only if the signed-in user is one of its managers."""
        self.team = get_object_or_404(
            Team,
            slug=self.kwargs["team_slug"],
            members__user=self.request.user,
            members__manager=True,
        )
        return self.team

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """Add the team to the confirmation page."""
        return super().get_context_data(team=self.team, **kwargs)

    def post(self, request: AuthenticatedHttpRequest, team_slug: str) -> HttpResponse:
        """Delete the confirmed team and return its manager to My Teams."""
        if request.POST.get("team_id") != str(self.team.pk):
            raise Http404
        try:
            delete_team(team=self.team, actor=request.user)
        except (Team.DoesNotExist, ValidationError) as exc:
            raise Http404 from exc
        messages.success(request, f"You deleted {self.team.name}.")
        return redirect("my_teams")


class TeamMemberRoleView(TermsAcceptedMixin, PermissionRequiredMixin, View):
    """Let team managers set a member's role."""

    request: AuthenticatedHttpRequest
    login_url: str
    permission_required = "main.manage_team_members"
    return_404 = True
    team: Team

    def get_permission_object(self) -> Team:
        """Return the team whose manager permission is required."""
        self.team = get_object_or_404(Team, slug=self.kwargs["team_slug"])
        return self.team

    def post(
        self, request: AuthenticatedHttpRequest, team_slug: str, membership_id: int
    ) -> HttpResponse:
        """Set the requested role and return the manager to the team page."""
        membership = get_object_or_404(TeamMembership, pk=membership_id, team=self.team)
        manager_value = request.POST.get("manager")
        if manager_value not in {"true", "false"}:
            return HttpResponseBadRequest("manager must be 'true' or 'false'.")

        is_manager = manager_value == "true"
        try:
            change_member_role(
                team=self.team,
                actor=cast("UserType", request.user),
                member=membership.user,
                is_manager=is_manager,
            )
        except TeamMembership.DoesNotExist as exc:
            raise Http404 from exc
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        else:
            if membership.user == request.user and not is_manager:
                messages.success(request, "You are no longer a manager of this team.")
            elif is_manager:
                messages.success(
                    request,
                    f"{membership.user.get_full_name() or membership.user.username} "
                    "is now a manager of this team.",
                )
            else:
                messages.success(
                    request,
                    f"{membership.user.get_full_name() or membership.user.username} "
                    "is no longer a manager of this team.",
                )
        return redirect("team-detail", slug=self.team.slug)


class TeamMemberRemovalView(TermsAcceptedMixin, PermissionRequiredMixin, TemplateView):
    """Let a team manager confirm removing a member."""

    request: AuthenticatedHttpRequest
    template_name = "main/team_member_remove_confirmation.html"
    login_url: str
    permission_required = "main.manage_team_members"
    accept_global_perms = False
    return_404 = True
    team: Team

    def get_permission_object(self) -> Team:
        """Return the team only when the signed-in user is one of its managers."""
        self.team = get_object_or_404(
            Team,
            slug=self.kwargs["team_slug"],
            members__user=self.request.user,
            members__manager=True,
        )
        return self.team

    def _get_membership(self) -> TeamMembership:
        """Return the member to remove, restricted to this team."""
        return get_object_or_404(
            TeamMembership.objects.select_related("user"),
            pk=self.kwargs["membership_id"],
            team=self.team,
        )

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        """Add the team and member to the confirmation page."""
        return super().get_context_data(
            team=self.team, membership=self._get_membership(), **kwargs
        )

    def post(
        self, request: AuthenticatedHttpRequest, team_slug: str, membership_id: int
    ) -> HttpResponse:
        """Remove the confirmed member and return the manager to the team page."""
        membership = self._get_membership()
        try:
            remove_member(
                team=self.team,
                actor=cast("UserType", request.user),
                member=membership.user,
            )
        except (Team.DoesNotExist, TeamMembership.DoesNotExist) as exc:
            raise Http404 from exc
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        else:
            member_name = membership.user.get_full_name() or membership.user.username
            messages.success(
                request, f"You removed {member_name} from {self.team.name}."
            )
        return redirect("team-detail", slug=self.team.slug)


class TeamInvitationLinkView(TermsAcceptedMixin, PermissionRequiredMixin, TemplateView):
    """Let team managers generate links to share outside the application."""

    request: AuthenticatedHttpRequest
    template_name = "main/team_invitation_link.html"
    login_url: str
    permission_required = "main.manage_team_members"
    accept_global_perms = False
    return_404 = True
    team: Team

    def get_permission_object(self) -> Team:
        """Return the team whose manager permission is required."""
        self.team = get_object_or_404(Team, slug=self.kwargs["team_slug"])
        return self.team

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
