"""Test suite for team views."""

import json
from http import HTTPStatus
from urllib import parse as parseUrl

import pytest
from django.urls import reverse
from guardian.shortcuts import assign_perm, remove_perm
from pytest_django.asserts import assertContains, assertNotContains, assertTemplateUsed

from main.models import SkillProfile, Team, TeamMembership, User
from main.team_services import create_team, generate_invitation_token
from main.views import team_views

from .view_utils import (
    BS4Mixin,
    LoginRequiredMixin,
    TemplateOkMixin,
    tag_with_text_filter,
)


class TestTeamCreateView(LoginRequiredMixin, TemplateOkMixin, BS4Mixin):
    """Test team creation through the account form."""

    _template_name = "main/team-create-form.html"

    def _get_url(self, **kwargs) -> str:
        return reverse("team-create")

    @pytest.mark.django_db
    def test_user_creates_team_as_its_only_manager(
        self, client_logged_in, user
    ) -> None:
        """A user with no teams or assessments can create a team and see its roster."""
        response = client_logged_in.post(
            self._get_url(),
            {"name": "Research team", "description": "A team for planning research."},
            follow=True,
        )

        assert response.redirect_chain == [
            (reverse("team-detail", kwargs={"slug": "research-team"}), HTTPStatus.FOUND)
        ]
        assertContains(response, "<h1>Research team</h1>", html=True)
        assertContains(response, "A team for planning research.")
        assertContains(response, "test user")
        assertContains(response, "Manager")

    @pytest.mark.django_db
    def test_cancel_returns_to_my_teams(self, auth_soup) -> None:
        """The create form provides a link back to My Teams."""
        cancel_link = auth_soup.find(tag_with_text_filter("a", "Cancel"))

        assert cancel_link is not None
        assert cancel_link["href"] == reverse("my_teams")

    @pytest.mark.parametrize("method", ["get", "post"])
    @pytest.mark.django_db
    def test_user_must_accept_terms_before_creating_a_team(
        self, client, user, method
    ) -> None:
        """Users who have not accepted the terms cannot open or submit the form."""
        user.agreed_to_tos = False
        user.save(update_fields=["agreed_to_tos"])
        client.force_login(user)

        response = getattr(client, method)(
            self._get_url(),
            {"name": "Research team", "description": "A team for planning research."},
        )

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("terms_acceptance")

    @pytest.mark.parametrize(
        ("name", "expected_error"),
        [
            ("Imaging Lab", "Team with this Name already exists."),
            ("Imaging-Lab", "Choose a different name. The team URL is already in use."),
            ("!!!", "Choose a name that can be used in a team URL."),
            ("\ufb03" * 100, "Choose a name that can be used in a team URL."),
        ],
        ids=["duplicate-name", "duplicate-url", "empty-url", "long-url"],
    )
    @pytest.mark.django_db
    def test_rejected_name_keeps_the_description(
        self, client_logged_in, django_user_model, name, expected_error
    ) -> None:
        """Tell the user what is wrong with the name without losing their work."""
        other_user = django_user_model.objects.create_user(username="other-manager")
        create_team(user=other_user, name="Imaging Lab", description="Another team.")

        response = client_logged_in.post(
            self._get_url(), {"name": name, "description": "Keep these details."}
        )

        assert response.status_code == HTTPStatus.OK
        assert response.context["form"].errors["name"] == [expected_error]
        assert response.context["form"]["description"].value() == "Keep these details."
        assertContains(response, expected_error)


@pytest.mark.django_db
class TestTeamInvitationLinkView(LoginRequiredMixin, TemplateOkMixin):
    """Test the manager's team invitation-link page."""

    _template_name = "main/team_invitation_link.html"

    @pytest.fixture(autouse=True)
    def create_team_for_view(self, user) -> None:
        """Create a team whose manager can use the invitation-link page."""
        self.team = create_team(
            user=user, name="Shared team", description="Invitation flow"
        )

    def _get_url(self, **kwargs) -> str:
        return reverse("team-invitation-link", kwargs={"team_slug": self.team.slug})

    def test_manager_generates_link_and_acceptance_requires_post(
        self, client, django_user_model, user
    ) -> None:
        """Managers can share a link; membership starts after explicit acceptance."""
        invitee = django_user_model.objects.create_user(
            username="invitee", agreed_to_tos=True
        )
        client.force_login(user)

        response = client.get(self._get_url())

        assert response.status_code == HTTPStatus.OK
        assert response.context["team"] == self.team
        assert not TeamMembership.objects.filter(team=self.team, user=invitee).exists()

        response = client.post(self._get_url())

        assert response.status_code == HTTPStatus.OK
        invitation_url = response.context["invitation_url"]
        assert invitation_url.startswith("http://testserver/teams/shared-team/")
        assert "expires" in response.content.decode().lower()
        assert not TeamMembership.objects.filter(team=self.team, user=invitee).exists()

        client.force_login(invitee)
        response = client.get(invitation_url)

        assert response.status_code == HTTPStatus.OK
        assert response.context["team"] == self.team
        assert not TeamMembership.objects.filter(team=self.team, user=invitee).exists()

        response = client.post(invitation_url)

        assert response.status_code == HTTPStatus.OK
        assert response.context["already_member"] is False
        membership = TeamMembership.objects.get(team=self.team, user=invitee)
        assert not membership.manager
        assert invitee.has_perm("main.view_team", self.team)

    def test_non_manager_cannot_open_or_submit_link_generator(
        self, client, django_user_model
    ) -> None:
        """Only managers may open or submit the team-link generator."""
        member = django_user_model.objects.create_user(
            username="regular-member", agreed_to_tos=True
        )
        TeamMembership.objects.create(user=member, team=self.team)
        client.force_login(member)

        get_response = client.get(self._get_url())
        post_response = client.post(self._get_url())

        assert get_response.status_code == HTTPStatus.NOT_FOUND
        assert post_response.status_code == HTTPStatus.NOT_FOUND
        assert b"404 - Page Not Found" in get_response.content
        assert b"404 - Page Not Found" in post_response.content

    def test_unknown_team_slug_returns_not_found(self, client, user) -> None:
        """A missing team slug does not expose a manager-only page."""
        client.force_login(user)
        url = reverse("team-invitation-link", kwargs={"team_slug": "no-such-team"})

        assert client.get(url).status_code == HTTPStatus.NOT_FOUND

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_user_must_accept_terms_before_generating_invitation_link(
        self, client, user, method
    ) -> None:
        """Terms acceptance gates link generation for every HTTP method."""
        user.agreed_to_tos = False
        user.save(update_fields=["agreed_to_tos"])
        client.force_login(user)

        response = getattr(client, method)(self._get_url())

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("terms_acceptance")
        assert TeamMembership.objects.filter(team=self.team).count() == 1


@pytest.mark.django_db
class TestTeamInvitationAcceptanceView(LoginRequiredMixin, TemplateOkMixin):
    """Test the acceptance page for team invitations."""

    _template_name = "main/team_invitation_accept.html"

    @pytest.fixture(autouse=True)
    def create_invitation_for_view(self, user) -> None:
        """Create a team-wide invitation for the acceptance-page tests."""
        self.team = create_team(
            user=user, name="Acceptance team", description="Invitation flow"
        )
        self.token = generate_invitation_token(team=self.team, invited_by=user)

    def _get_url(self, **kwargs) -> str:
        return reverse(
            "team-invitation-accept",
            kwargs={"team_slug": self.team.slug, "token": self.token},
        )

    def test_login_required(self, client) -> None:
        """A person must sign in before accepting a team invitation."""
        response = client.get(self._get_url())

        assert response.status_code == HTTPStatus.FOUND
        assert parseUrl.urlparse(response.url).path == reverse("login")
        assert parseUrl.parse_qs(parseUrl.urlparse(response.url).query)["next"] == [
            self._get_url()
        ]

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_user_must_accept_terms_before_accepting_invitation(
        self, client, django_user_model, method
    ) -> None:
        """Terms acceptance gates invitation access and membership creation."""
        invitee = django_user_model.objects.create_user(
            username="terms-unaccepted-invitee", agreed_to_tos=False
        )
        client.force_login(invitee)

        response = getattr(client, method)(self._get_url())

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("terms_acceptance")
        assert not TeamMembership.objects.filter(team=self.team, user=invitee).exists()

    def test_existing_member_acceptance_does_not_duplicate_membership(
        self, client, user
    ):
        """Accepting a link as a current member is a harmless no-op."""
        client.force_login(user)

        response = client.post(self._get_url())

        assert response.status_code == HTTPStatus.OK
        assert response.context["already_member"] is True
        assert TeamMembership.objects.filter(team=self.team, user=user).count() == 1

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_changed_team_slug_shows_invalid_link_page(
        self, client, django_user_model, user, method
    ) -> None:
        """An invitation URL is rejected when its team slug is no longer current."""
        invitee = django_user_model.objects.create_user(
            username="slug-invitee", agreed_to_tos=True
        )
        client.force_login(invitee)
        old_url = self._get_url()
        self.team.slug = "renamed-team"
        self.team.save()

        response = getattr(client, method)(old_url)

        assert response.status_code == HTTPStatus.BAD_REQUEST
        assert response.templates[0].name == "main/team_invitation_invalid.html"
        assert not TeamMembership.objects.filter(team=self.team, user=invitee).exists()


@pytest.mark.django_db
class TestTeamMemberRoleView:
    """Test manager role changes through the team member role endpoint."""

    @pytest.fixture(autouse=True)
    def create_team_and_member(self, user, django_user_model) -> None:
        """Create a manager and a regular member of the same team."""
        self.team = create_team(
            user=user, name="Role change team", description="Role change flow"
        )
        self.member = django_user_model.objects.create_user(
            username="role-change-member", agreed_to_tos=True
        )
        TeamMembership.objects.create(user=self.member, team=self.team)

    def _get_url(self, membership: TeamMembership) -> str:
        return reverse(
            "team-member-role",
            kwargs={"team_slug": self.team.slug, "membership_id": membership.pk},
        )

    def test_manager_can_promote_a_team_member(self, client, user) -> None:
        """A manager can promote a member by submitting the desired role."""
        membership = TeamMembership.objects.get(team=self.team, user=self.member)
        client.force_login(user)

        response = client.post(
            self._get_url(membership), {"manager": "true"}, follow=True
        )

        assert response.status_code == HTTPStatus.OK
        assert response.redirect_chain == [
            (
                reverse("team-detail", kwargs={"slug": self.team.slug}),
                HTTPStatus.FOUND,
            )
        ]
        membership.refresh_from_db()
        assert membership.manager
        assertContains(response, "role-change-member is now a manager of this team.")
        assertContains(response, "alert-success")

    def test_repeating_a_role_change_keeps_the_requested_role(
        self, client, user
    ) -> None:
        """Repeating a promotion request does not undo the promotion."""
        membership = TeamMembership.objects.get(team=self.team, user=self.member)
        client.force_login(user)

        client.post(self._get_url(membership), {"manager": "true"})
        response = client.post(
            self._get_url(membership), {"manager": "true"}, follow=True
        )

        assert response.status_code == HTTPStatus.OK
        membership.refresh_from_db()
        assert membership.manager
        assertContains(response, "role-change-member is now a manager of this team.")

    def test_last_manager_cannot_demote_themselves(self, client, user) -> None:
        """A last manager remains a manager and sees the model's error."""
        membership = TeamMembership.objects.get(team=self.team, user=user)
        client.force_login(user)

        response = client.post(
            self._get_url(membership), {"manager": "false"}, follow=True
        )

        assert response.status_code == HTTPStatus.OK
        membership.refresh_from_db()
        assert membership.manager
        assertContains(response, "A team must retain at least one manager.")
        assertContains(response, "alert-danger")

    def test_regular_member_cannot_change_a_role(self, client) -> None:
        """A regular member cannot submit role changes."""
        membership = TeamMembership.objects.get(team=self.team, user=self.member)
        client.force_login(self.member)

        response = client.post(self._get_url(membership), {"manager": "true"})

        assert response.status_code == HTTPStatus.NOT_FOUND
        membership.refresh_from_db()
        assert not membership.manager

    def test_outsider_cannot_change_a_role(self, client, django_user_model) -> None:
        """A person outside the team receives a not-found response."""
        outsider = django_user_model.objects.create_user(
            username="role-change-outsider", agreed_to_tos=True
        )
        membership = TeamMembership.objects.get(team=self.team, user=self.member)
        client.force_login(outsider)

        response = client.post(self._get_url(membership), {"manager": "true"})

        assert response.status_code == HTTPStatus.NOT_FOUND
        membership.refresh_from_db()
        assert not membership.manager

    def test_role_change_requires_a_valid_manager_value(self, client, user) -> None:
        """Only explicit true or false role values are accepted."""
        membership = TeamMembership.objects.get(team=self.team, user=self.member)
        client.force_login(user)

        response = client.post(self._get_url(membership), {"manager": "yes"})

        assert response.status_code == HTTPStatus.BAD_REQUEST
        membership.refresh_from_db()
        assert not membership.manager

    def test_role_change_is_post_only(self, client, user) -> None:
        """The role endpoint does not change roles through GET requests."""
        membership = TeamMembership.objects.get(team=self.team, user=self.member)
        client.force_login(user)

        response = client.get(self._get_url(membership))

        assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED
        membership.refresh_from_db()
        assert not membership.manager

    def test_membership_from_another_team_is_not_found(
        self, client, user, django_user_model
    ) -> None:
        """A manager cannot use their team's endpoint for another team's member."""
        other_manager = django_user_model.objects.create_user(
            username="other-team-manager", agreed_to_tos=True
        )
        other_team = create_team(
            user=other_manager, name="Other team", description="Separate membership"
        )
        other_member = django_user_model.objects.create_user(
            username="other-team-member", agreed_to_tos=True
        )
        membership = TeamMembership.objects.create(user=other_member, team=other_team)
        client.force_login(user)

        response = client.post(self._get_url(membership), {"manager": "true"})

        assert response.status_code == HTTPStatus.NOT_FOUND
        membership.refresh_from_db()
        assert not membership.manager

    def test_member_leaving_before_role_update_returns_not_found(
        self, client, user, monkeypatch
    ) -> None:
        """Return 404 if a member leaves after lookup but before the role update."""
        membership = TeamMembership.objects.get(team=self.team, user=self.member)
        client.force_login(user)
        change_role = team_views.change_member_role

        def member_leaves_before_role_change(**kwargs):
            TeamMembership.objects.get(pk=membership.pk).delete()
            return change_role(**kwargs)

        monkeypatch.setattr(
            team_views, "change_member_role", member_leaves_before_role_change
        )

        response = client.post(self._get_url(membership), {"manager": "true"})

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert not TeamMembership.objects.filter(pk=membership.pk).exists()

    def test_role_change_requires_accepted_terms(self, client, user) -> None:
        """A manager without accepted terms is redirected before changing roles."""
        membership = TeamMembership.objects.get(team=self.team, user=self.member)
        user.agreed_to_tos = False
        user.save(update_fields=["agreed_to_tos"])
        client.force_login(user)

        response = client.post(self._get_url(membership), {"manager": "true"})

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("terms_acceptance")
        membership.refresh_from_db()
        assert not membership.manager


@pytest.mark.django_db
class TestTeamManagerRoleConfirmationView:
    """Test the manager's self-demotion confirmation page."""

    @pytest.fixture(autouse=True)
    def create_team_for_view(self, user) -> None:
        """Create a team managed by the default user."""
        self.team = create_team(
            user=user, name="Confirmation team", description="Confirm role change"
        )

    def _get_url(self) -> str:
        return reverse(
            "team-manager-demotion-confirmation",
            kwargs={"team_slug": self.team.slug},
        )

    def test_manager_can_confirm_their_own_role_change(self, client, user) -> None:
        """The page explains self-demotion and offers confirm and cancel actions."""
        membership = TeamMembership.objects.get(team=self.team, user=user)
        client.force_login(user)

        response = client.get(self._get_url())

        assert response.status_code == HTTPStatus.OK
        assertContains(response, "<h1>Remove your manager role?</h1>", html=True)
        role_url = reverse(
            "team-member-role",
            kwargs={
                "team_slug": self.team.slug,
                "membership_id": membership.pk,
            },
        )
        assertContains(response, f'action="{role_url}"')
        assertContains(response, 'name="manager" value="false"')
        assertContains(response, 'name="csrfmiddlewaretoken"')
        assertContains(
            response,
            f'href="{reverse("team-detail", kwargs={"slug": self.team.slug})}"',
        )
        assert membership.manager

    def test_regular_member_cannot_open_the_confirmation_page(
        self, client, django_user_model
    ) -> None:
        """A regular member cannot open the manager confirmation page."""
        member = django_user_model.objects.create_user(
            username="confirmation-member", agreed_to_tos=True
        )
        TeamMembership.objects.create(user=member, team=self.team)
        client.force_login(member)

        response = client.get(self._get_url())

        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_superuser_without_team_membership_cannot_open_confirmation(
        self, client, admin_user
    ) -> None:
        """A global superuser still needs to be a manager for this page."""
        client.force_login(admin_user)

        response = client.get(self._get_url())

        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_manager_can_confirm_self_demoting_when_another_manager_remains(
        self, client, user, django_user_model
    ) -> None:
        """Confirming self-demotion removes the role when another manager remains."""
        other_manager = django_user_model.objects.create_user(
            username="remaining-manager", agreed_to_tos=True
        )
        TeamMembership.objects.create(user=other_manager, team=self.team, manager=True)
        membership = TeamMembership.objects.get(team=self.team, user=user)
        client.force_login(user)

        confirmation = client.get(self._get_url())
        assert confirmation.status_code == HTTPStatus.OK
        response = client.post(
            reverse(
                "team-member-role",
                kwargs={
                    "team_slug": self.team.slug,
                    "membership_id": membership.pk,
                },
            ),
            {"manager": "false"},
            follow=True,
        )

        assert response.status_code == HTTPStatus.OK
        membership.refresh_from_db()
        assert not membership.manager
        assertContains(response, "You are no longer a manager of this team.")
        assertContains(response, "alert-success")


@pytest.mark.django_db
class TestTeamMemberRemovalView:
    """Test manager confirmation and removal of team members."""

    @pytest.fixture(autouse=True)
    def create_team_and_member(self, user, django_user_model) -> None:
        """Create a manager and a regular member of the same team."""
        self.team = create_team(
            user=user, name="Removal team", description="Removal tests"
        )
        self.member = django_user_model.objects.create_user(
            username="removal-member", agreed_to_tos=True
        )
        self.membership = TeamMembership.objects.create(
            user=self.member, team=self.team
        )

    def _get_url(self, membership: TeamMembership | None = None) -> str:
        membership = membership or self.membership
        return reverse(
            "team-member-remove",
            kwargs={"team_slug": self.team.slug, "membership_id": membership.pk},
        )

    @pytest.mark.parametrize("target_is_manager", [False, True])
    def test_manager_sees_the_same_confirmation_for_any_member_role(
        self, client, user, target_is_manager
    ) -> None:
        """The confirmation names the member without role-specific warnings."""
        if target_is_manager:
            self.membership.manager = True
            self.membership.save()
        client.force_login(user)

        response = client.get(self._get_url())

        assert response.status_code == HTTPStatus.OK
        assertContains(
            response,
            "<h1>Remove removal-member from Removal team?</h1>",
            html=True,
        )
        assertContains(
            response,
            "Other team members will no longer be able to see their skill profile "
            "through this team.",
        )
        assertContains(
            response, "Their skill profile and assessments will not be deleted."
        )
        assertContains(response, f'action="{self._get_url()}"')
        assertContains(response, 'name="csrfmiddlewaretoken"')
        assertContains(
            response,
            f'href="{reverse("team-detail", kwargs={"slug": self.team.slug})}"',
        )
        assert TeamMembership.objects.filter(pk=self.membership.pk).exists()

    @pytest.mark.parametrize("target_is_manager", [False, True])
    def test_manager_can_remove_a_member_and_their_access_ends(
        self, client, user, target_is_manager
    ) -> None:
        """Confirming removal ends team access but keeps the personal profile."""
        if target_is_manager:
            self.membership.manager = True
            self.membership.save()
        client.force_login(user)

        response = client.post(self._get_url(), follow=True)

        assert response.status_code == HTTPStatus.OK
        assert response.redirect_chain == [
            (
                reverse("team-detail", kwargs={"slug": self.team.slug}),
                HTTPStatus.FOUND,
            )
        ]
        assertContains(response, "You removed removal-member from Removal team.")
        assertContains(response, "alert-success")
        assert not TeamMembership.objects.filter(pk=self.membership.pk).exists()
        assert self.member.profile.pk is not None

        client.force_login(self.member)
        team_url = reverse("team-detail", kwargs={"slug": self.team.slug})
        assert client.get(team_url).status_code == HTTPStatus.NOT_FOUND
        my_teams_response = client.get(reverse("my_teams"))
        assert my_teams_response.status_code == HTTPStatus.OK
        assertNotContains(my_teams_response, self.team.name)

    def test_last_manager_cannot_be_removed(self, client, user) -> None:
        """The model keeps the last manager and the view shows its clear error."""
        membership = TeamMembership.objects.get(team=self.team, user=user)
        client.force_login(user)

        response = client.post(self._get_url(membership), follow=True)

        assert response.status_code == HTTPStatus.OK
        membership.refresh_from_db()
        assert membership.manager
        assertContains(response, "A team must retain at least one manager.")
        assertContains(response, "alert-danger")

    @pytest.mark.parametrize("method", ["get", "post"])
    @pytest.mark.parametrize(
        "role",
        ["member", "outsider", "superuser", "manager-without-permission"],
    )
    def test_only_a_team_manager_can_open_or_submit_removal(
        self, client, user, django_user_model, admin_user, role, method
    ) -> None:
        """Both requests return 404 for people without team manager permission."""
        if role == "member":
            actor = self.member
        elif role == "superuser":
            actor = admin_user
        elif role == "manager-without-permission":
            actor = user
            remove_perm("main.manage_team_members", actor, self.team)
        else:
            actor = django_user_model.objects.create_user(
                username="removal-outsider", agreed_to_tos=True
            )
        client.force_login(actor)

        response = getattr(client, method)(self._get_url())

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert TeamMembership.objects.filter(pk=self.membership.pk).exists()

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_membership_from_another_team_is_not_found(
        self, client, user, django_user_model, method
    ) -> None:
        """A team manager cannot use their team's URL for another team's member."""
        other_manager = django_user_model.objects.create_user(
            username="other-removal-manager", agreed_to_tos=True
        )
        other_team = create_team(
            user=other_manager, name="Other removal team", description="Other team"
        )
        other_member = django_user_model.objects.create_user(
            username="other-removal-member", agreed_to_tos=True
        )
        other_membership = TeamMembership.objects.create(
            user=other_member, team=other_team
        )
        client.force_login(user)

        response = getattr(client, method)(self._get_url(other_membership))

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert TeamMembership.objects.filter(pk=other_membership.pk).exists()

    def test_removal_requires_accepted_terms(self, client, user) -> None:
        """Terms acceptance is checked before a member can be removed."""
        user.agreed_to_tos = False
        user.save(update_fields=["agreed_to_tos"])
        client.force_login(user)

        response = client.post(self._get_url())

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("terms_acceptance")
        assert TeamMembership.objects.filter(pk=self.membership.pk).exists()


@pytest.mark.django_db
class TestTeamLeaveView(LoginRequiredMixin):
    """Test how a member confirms that they want to leave a team."""

    @pytest.fixture(autouse=True)
    def create_team_for_view(self, user) -> None:
        """Create a team managed by the default user."""
        self.team = create_team(
            user=user, name="Leaving team", description="Leave tests"
        )

    @pytest.fixture
    def member(self, django_user_model) -> User:
        """Add a regular member, who has accepted the terms, to the team."""
        member = django_user_model.objects.create_user(
            username="leaving-member", agreed_to_tos=True
        )
        TeamMembership.objects.create(user=member, team=self.team)
        return member

    def _get_url(self, **kwargs) -> str:
        return reverse("team-leave", kwargs={"team_slug": self.team.slug})

    def test_member_sees_what_leaving_changes(self, client, member) -> None:
        """The page explains the consequences and offers confirm and cancel."""
        client.force_login(member)

        response = client.get(self._get_url())

        assert response.status_code == HTTPStatus.OK
        assertContains(response, "<h1>Leave Leaving team?</h1>", html=True)
        assertContains(
            response,
            "Other team members will no longer be able to see your skill profile "
            "through this team.",
        )
        assertContains(
            response, "Your skill profile and assessments will not be deleted."
        )
        assertContains(response, f'action="{self._get_url()}"')
        assertContains(response, 'name="csrfmiddlewaretoken"')
        assertContains(
            response,
            f'href="{reverse("team-detail", kwargs={"slug": self.team.slug})}"',
        )
        assert TeamMembership.objects.filter(team=self.team, user=member).exists()

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_non_members_are_not_found(
        self, client, django_user_model, admin_user, method
    ) -> None:
        """Outsiders, including superusers, cannot leave a team they are not in."""
        outsider = django_user_model.objects.create_user(
            username="outsider", agreed_to_tos=True
        )
        unknown_url = reverse("team-leave", kwargs={"team_slug": "no-such-team"})

        for person in (outsider, admin_user):
            client.force_login(person)
            response = getattr(client, method)(self._get_url())
            assert response.status_code == HTTPStatus.NOT_FOUND
            assert (
                getattr(client, method)(unknown_url).status_code == HTTPStatus.NOT_FOUND
            )

    def test_member_leaves_and_returns_to_my_teams(self, client, member) -> None:
        """After leaving, the team is gone from My Teams and its page is hidden."""
        client.force_login(member)

        response = client.post(self._get_url(), follow=True)

        assert response.redirect_chain == [(reverse("my_teams"), HTTPStatus.FOUND)]
        assertContains(response, "You have left Leaving team.")
        assertContains(response, "alert-success")
        assert list(response.context["memberships"]) == []
        assert not TeamMembership.objects.filter(team=self.team, user=member).exists()
        team_url = reverse("team-detail", kwargs={"slug": self.team.slug})
        assert client.get(team_url).status_code == HTTPStatus.NOT_FOUND

    def test_last_manager_is_told_how_to_hand_over_instead(self, client, user) -> None:
        """The only manager cannot confirm, and sees what they can do instead."""
        client.force_login(user)

        response = client.get(self._get_url())

        assert response.status_code == HTTPStatus.OK
        assertContains(response, "You are the only manager of this team.")
        assertContains(response, "Make another member a manager, then leave.")
        assertContains(response, "invite someone first")
        assertContains(
            response,
            "To remove the team for every member, go back to the team page "
            "and choose Delete team.",
        )
        assertNotContains(response, f'action="{self._get_url()}"')
        assertContains(
            response,
            f'href="{reverse("team-detail", kwargs={"slug": self.team.slug})}"',
        )

    def test_manager_with_another_manager_is_warned_and_can_leave(
        self, client, user, member
    ) -> None:
        """A manager is told their invitation links may stop working, then leaves."""
        other = TeamMembership.objects.get(team=self.team, user=member)
        other.manager = True
        other.save()
        client.force_login(user)

        confirmation = client.get(self._get_url())
        response = client.post(self._get_url())

        assertContains(confirmation, "Invitation links you created may stop working.")
        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("my_teams")
        assert not TeamMembership.objects.filter(team=self.team, user=user).exists()

    def test_regular_member_is_not_warned_about_invitation_links(
        self, client, member
    ) -> None:
        """Only managers can create invitation links, so members see no warning."""
        client.force_login(member)

        response = client.get(self._get_url())

        assertNotContains(response, "Invitation links you created")

    def test_last_manager_submitting_is_sent_back_with_an_error(
        self, client, user
    ) -> None:
        """The rule is checked again on submit, for example from a stale page."""
        client.force_login(user)

        response = client.post(self._get_url(), follow=True)

        team_url = reverse("team-detail", kwargs={"slug": self.team.slug})
        assert response.redirect_chain == [(team_url, HTTPStatus.FOUND)]
        assertContains(
            response,
            "You are the only manager of this team. "
            "Make another member a manager before you leave.",
        )
        assertContains(response, "alert-danger")
        assert TeamMembership.objects.get(team=self.team, user=user).manager

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_member_must_accept_terms_before_leaving(
        self, client, member, method
    ) -> None:
        """Terms acceptance gates the page and the action."""
        member.agreed_to_tos = False
        member.save(update_fields=["agreed_to_tos"])
        client.force_login(member)

        response = getattr(client, method)(self._get_url())

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("terms_acceptance")
        assert TeamMembership.objects.filter(team=self.team, user=member).exists()


@pytest.mark.django_db
class TestTeamDeleteView(LoginRequiredMixin, BS4Mixin):
    """Test the team deletion confirmation and its access rules."""

    @pytest.fixture(autouse=True)
    def create_team_for_view(self, user) -> None:
        """Create a team managed by the default user."""
        self.team = create_team(
            user=user, name="Disbanding team", description="Team deletion tests"
        )

    def _get_url(self, **kwargs) -> str:
        return reverse("team-delete", kwargs={"team_slug": self.team.slug})

    def test_manager_can_confirm_deletion_with_other_managers(
        self, client, auth_soup, django_user_model
    ) -> None:
        """Opening the page leaves the team intact; confirming deletes it."""
        other_manager = django_user_model.objects.create_user(username="other-manager")
        TeamMembership.objects.create(user=other_manager, team=self.team, manager=True)
        heading = auth_soup.find(tag_with_text_filter("h1", "Delete Disbanding team?"))
        form = auth_soup.find("form", action=self._get_url(), method="post")
        cancel = auth_soup.find(tag_with_text_filter("a", "Cancel"))

        assert heading is not None
        assert "This cannot be undone." in auth_soup.get_text(" ", strip=True)
        assert form is not None
        assert form.find(tag_with_text_filter("button", "Delete team")) is not None
        assert form.select_one('input[name="csrfmiddlewaretoken"]') is not None
        assert cancel is not None
        team_url = reverse("team-detail", kwargs={"slug": self.team.slug})
        assert cancel["href"] == team_url
        assert client.get(team_url).status_code == HTTPStatus.OK

        team_id = form.select_one('input[type="hidden"][name="team_id"]')
        assert team_id is not None
        response = client.post(
            self._get_url(), {"team_id": team_id["value"]}, follow=True
        )

        assert response.redirect_chain == [(reverse("my_teams"), HTTPStatus.FOUND)]
        assertContains(response, "You deleted Disbanding team.")
        assertContains(response, "alert-success")
        assertNotContains(response, f'href="{team_url}"')
        assert not Team.objects.filter(pk=self.team.pk).exists()

    @pytest.mark.parametrize("method", ["get", "post"])
    @pytest.mark.parametrize(
        "role",
        [
            "member",
            "member-with-permission",
            "outsider",
            "superuser",
            "manager-without-permission",
        ],
    )
    def test_both_manager_membership_and_delete_permission_are_required(
        self, client, user, django_user_model, admin_user, role, method
    ) -> None:
        """Both requests hide the action from people missing either requirement."""
        if role == "manager-without-permission":
            person = user
            remove_perm("main.delete_team", person, self.team)
        elif role == "superuser":
            person = admin_user
        else:
            person = django_user_model.objects.create_user(
                username=role, agreed_to_tos=True
            )
            if role != "outsider":
                TeamMembership.objects.create(user=person, team=self.team)
            if role == "member-with-permission":
                assign_perm("main.delete_team", person, self.team)
        client.force_login(person)

        response = getattr(client, method)(self._get_url(), {"team_id": self.team.pk})

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert Team.objects.filter(pk=self.team.pk).exists()

    def test_old_confirmation_cannot_delete_replacement_team(
        self, client, user, auth_soup
    ) -> None:
        """A new team at the same address needs its own confirmation."""
        form = auth_soup.find("form", action=self._get_url(), method="post")
        assert form is not None
        team_id = form.select_one('input[name="team_id"]')
        assert team_id is not None
        confirmation = {"team_id": team_id["value"]}
        response = client.post(self._get_url(), confirmation)
        assert response.status_code == HTTPStatus.FOUND

        replacement = create_team(
            user=user, name=self.team.name, description="A replacement team"
        )
        assert replacement.slug == self.team.slug
        response = client.post(self._get_url(), confirmation)

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert Team.objects.filter(pk=replacement.pk).exists()

    def test_old_invitation_is_invalid_after_deletion(
        self, client_logged_in, user, django_user_model
    ) -> None:
        """An invitation stops working when its manager deletes the team."""
        invitee = django_user_model.objects.create_user(
            username="invitee", agreed_to_tos=True
        )
        token = generate_invitation_token(team=self.team, invited_by=user)
        invitation_url = reverse(
            "team-invitation-accept",
            kwargs={"team_slug": self.team.slug, "token": token},
        )
        response = client_logged_in.post(self._get_url(), {"team_id": self.team.pk})
        assert response.status_code == HTTPStatus.FOUND

        client_logged_in.force_login(invitee)
        for request in (client_logged_in.get, client_logged_in.post):
            response = request(invitation_url)
            assert response.status_code == HTTPStatus.BAD_REQUEST
            assertTemplateUsed(response, "main/team_invitation_invalid.html")


@pytest.mark.django_db
class TestTeamDetailView(LoginRequiredMixin, TemplateOkMixin, BS4Mixin):
    """Test the team page shown to team members."""

    _template_name = "main/team-detail.html"

    @pytest.fixture(autouse=True)
    def create_team_for_view(self, user) -> None:
        """Create a team managed by the default user."""
        self.team = create_team(
            user=user, name="Research team", description="Team page tests"
        )

    @pytest.fixture
    def members(self, django_user_model) -> list[User]:
        """Add two regular members, who have accepted the terms, to the team."""
        members = []
        for index in range(2):
            member = django_user_model.objects.create_user(
                username=f"member-{index}", agreed_to_tos=True
            )
            TeamMembership.objects.create(user=member, team=self.team)
            members.append(member)
        return members

    def _get_url(self, **kwargs) -> str:
        return reverse("team-detail", kwargs={"slug": self.team.slug})

    def test_member_sees_the_team_page(self, client, members) -> None:
        """A regular member can open their team's page."""
        client.force_login(members[0])

        response = client.get(self._get_url())

        assert response.status_code == HTTPStatus.OK
        assert response.context["team"] == self.team
        assert "<h1>Research team</h1>" in response.content.decode()

    def test_non_member_and_unknown_team_are_not_found(
        self, client, django_user_model
    ) -> None:
        """People outside a team cannot tell whether it exists."""
        outsider = django_user_model.objects.create_user(
            username="outsider", agreed_to_tos=True
        )
        client.force_login(outsider)
        unknown_url = reverse("team-detail", kwargs={"slug": "no-such-team"})

        response = client.get(self._get_url())

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert b"404 - Page Not Found" in response.content
        assert client.get(unknown_url).status_code == HTTPStatus.NOT_FOUND

    def test_page_address_is_unchanged_when_team_is_renamed(self, client, user) -> None:
        """Renaming a team keeps its slug, so existing links keep working."""
        url = self._get_url()
        self.team.name = "Renamed team"
        self.team.save()
        client.force_login(user)

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert response.context["team"].name == "Renamed team"

    def test_user_must_accept_terms_before_viewing_team(self, client, user) -> None:
        """Terms acceptance gates the team page."""
        user.agreed_to_tos = False
        user.save(update_fields=["agreed_to_tos"])
        client.force_login(user)

        response = client.get(self._get_url())

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("terms_acceptance")

    def test_only_managers_see_the_invite_members_link(
        self, client, members, soup_factory
    ) -> None:
        """Managers can reach the invitation page from the team page."""
        invite_link = tag_with_text_filter("a", "Invite members")
        manager_link = soup_factory(authenticated=True).find(invite_link)

        client.force_login(members[0])
        member_soup = soup_factory()

        assert manager_link is not None
        assert manager_link["href"] == reverse(
            "team-invitation-link", kwargs={"team_slug": self.team.slug}
        )
        assert member_soup.find(invite_link) is None

    def test_members_see_a_leave_team_link_but_other_superusers_do_not(
        self, client, members, admin_user, soup_factory
    ) -> None:
        """Every member can reach the leave page; superusers outside the team cannot."""
        leave_link = tag_with_text_filter("a", "Leave team")
        leave_url = reverse("team-leave", kwargs={"team_slug": self.team.slug})

        client.force_login(members[0])
        member_link = soup_factory().find(leave_link)
        client.force_login(admin_user)
        superuser_link = soup_factory().find(leave_link)

        assert member_link is not None
        assert member_link["href"] == leave_url
        assert superuser_link is None

    def test_only_managers_with_permission_see_the_delete_team_link(
        self, client, user, members, admin_user, soup_factory
    ) -> None:
        """The page offers team deletion only to managers who can use it."""
        delete_link = tag_with_text_filter("a", "Delete team")
        manager_link = soup_factory(authenticated=True).find(delete_link)

        assert manager_link is not None
        assert manager_link["href"] == reverse(
            "team-delete", kwargs={"team_slug": self.team.slug}
        )
        assert "btn-danger" in manager_link["class"]

        remove_perm("main.delete_team", user, self.team)
        assert soup_factory().find(delete_link) is None
        for person in (members[0], admin_user):
            client.force_login(person)
            assert soup_factory().find(delete_link) is None

    def test_lists_team_members_with_their_role_by_name(
        self, django_user_model, soup_factory
    ) -> None:
        """List every team member by name with a manager or member badge."""
        for username, first, last, manager in (
            ("Zed", "", "", False),
            ("bob", "Bob", "Carter", False),
            ("brown", "Alice", "Brown", True),
        ):
            person = django_user_model.objects.create_user(
                username=username, first_name=first, last_name=last
            )
            TeamMembership.objects.create(user=person, team=self.team, manager=manager)

        soup = soup_factory(authenticated=True)

        roster = soup.find("table")
        assert roster is not None
        headings = [
            heading.get_text(strip=True) for heading in roster.select("thead th")
        ]
        assert headings == ["Name", "Role", "Actions"]
        rows = [
            [cell.get_text(" ", strip=True) for cell in row.select("td")[:2]]
            for row in roster.select("tbody tr")
        ]
        assert rows == [
            ["Alice Brown", "Manager"],
            ["Bob Carter", "Member"],
            ["test user", "Manager"],
            ["Zed", "Member"],
        ]
        assert roster.select_one("tbody tr .badge.bg-primary") is not None
        assert roster.select_one("tbody tr .badge.bg-secondary") is not None

    def test_only_managers_see_role_controls(
        self, client, members, soup_factory
    ) -> None:
        """Managers can promote members; regular members see no actions."""
        manager_soup = soup_factory(authenticated=True)
        manager_roster = manager_soup.find("table")
        assert manager_roster is not None
        manager_headings = [
            heading.get_text(strip=True)
            for heading in manager_roster.select("thead th")
        ]
        assert manager_headings == ["Name", "Role", "Actions"]

        member_row = next(
            row
            for row in manager_roster.select("tbody tr")
            if members[0].username in row.get_text(" ", strip=True)
        )
        promote_form = member_row.find("form")
        assert promote_form is not None
        assert promote_form["action"] == reverse(
            "team-member-role",
            kwargs={
                "team_slug": self.team.slug,
                "membership_id": members[0].teams.get(team=self.team).pk,
            },
        )
        assert promote_form.select_one('input[name="manager"][value="true"]')
        csrf_input = promote_form.select_one('input[name="csrfmiddlewaretoken"]')
        assert csrf_input is not None
        assert csrf_input["value"]
        promote_button = promote_form.find("button")
        assert promote_button is not None
        assert "Make manager" in promote_button.get_text(" ", strip=True)
        assert members[0].username in promote_button.get_text(" ", strip=True)

        client.force_login(members[0])
        member_roster = soup_factory().find("table")
        assert member_roster is not None
        member_headings = [
            heading.get_text(strip=True) for heading in member_roster.select("thead th")
        ]
        assert member_headings == ["Name", "Role"]

    def test_manager_can_remove_another_manager_but_not_themselves(
        self, members, soup_factory
    ) -> None:
        """Managers see removal for other members, including managers."""
        membership = TeamMembership.objects.get(team=self.team, user=members[0])
        membership.manager = True
        membership.save()
        soup = soup_factory(authenticated=True)
        roster = soup.find("table")
        assert roster is not None
        remove_link = tag_with_text_filter("a", "Remove from team")

        self_row = next(
            row
            for row in roster.select("tbody tr")
            if "test user" in row.get_text(" ", strip=True)
        )
        assert self_row.find(remove_link) is None

        other_manager_row = next(
            row
            for row in roster.select("tbody tr")
            if members[0].username in row.get_text(" ", strip=True)
        )
        link = other_manager_row.find(remove_link)
        assert link is not None
        assert link["href"] == reverse(
            "team-member-remove",
            kwargs={"team_slug": self.team.slug, "membership_id": membership.pk},
        )

    def test_superuser_outside_the_team_sees_no_member_removal_action(
        self, client, admin_user, members, soup_factory
    ) -> None:
        """Seeing the team as a superuser does not make them a team manager."""
        client.force_login(admin_user)

        assert (
            soup_factory().find(tag_with_text_filter("a", "Remove from team")) is None
        )

    def test_only_manager_sees_disabled_role_removal_control(
        self, soup_factory
    ) -> None:
        """A sole manager cannot remove their role and sees the reason."""
        soup = soup_factory(authenticated=True)
        roster = soup.find("table")
        assert roster is not None
        manager_row = next(
            row
            for row in roster.select("tbody tr")
            if "test user" in row.get_text(" ", strip=True)
        )
        remove_button = manager_row.find("button")
        assert remove_button is not None
        assert remove_button.has_attr("disabled")
        assert "Remove manager role" in remove_button.get_text(" ", strip=True)
        assert (
            "A team needs at least one manager. Make another member a manager first."
            in manager_row.get_text(" ", strip=True)
        )

    def test_self_demoting_needs_confirmation_but_other_demotions_do_not(
        self, members, soup_factory
    ) -> None:
        """Only the signed-in manager's own role change uses the confirmation page."""
        other_manager_membership = TeamMembership.objects.get(
            team=self.team, user=members[0]
        )
        other_manager_membership.manager = True
        other_manager_membership.save()
        soup = soup_factory(authenticated=True)
        roster = soup.find("table")
        assert roster is not None

        self_row = next(
            row
            for row in roster.select("tbody tr")
            if "test user" in row.get_text(" ", strip=True)
        )
        self_confirmation = self_row.find(
            "a",
            href=reverse(
                "team-manager-demotion-confirmation",
                kwargs={"team_slug": self.team.slug},
            ),
        )
        assert self_confirmation is not None

        other_manager_row = next(
            row
            for row in roster.select("tbody tr")
            if members[0].username in row.get_text(" ", strip=True)
        )
        demote_form = other_manager_row.find("form")
        assert demote_form is not None
        assert demote_form.select_one('input[name="manager"][value="false"]')
        assert demote_form["action"] == reverse(
            "team-member-role",
            kwargs={
                "team_slug": self.team.slug,
                "membership_id": other_manager_membership.pk,
            },
        )

    def test_manager_can_demote_another_manager_from_the_roster(
        self, client, user, members, soup_factory
    ) -> None:
        """A manager can submit the demotion form from another manager's row."""
        membership = TeamMembership.objects.get(team=self.team, user=members[0])
        membership.manager = True
        membership.save()
        client.force_login(user)

        soup = soup_factory(authenticated=True)
        role_url = reverse(
            "team-member-role",
            kwargs={"team_slug": self.team.slug, "membership_id": membership.pk},
        )
        form = soup.find("form", action=role_url)
        assert form is not None
        assert form.find("input", attrs={"name": "manager"})["value"] == "false"

        response = client.post(role_url, {"manager": "false"}, follow=True)

        assert response.status_code == HTTPStatus.OK
        assert response.redirect_chain == [
            (
                reverse("team-detail", kwargs={"slug": self.team.slug}),
                HTTPStatus.FOUND,
            )
        ]
        assertContains(response, "member-0 is no longer a manager of this team.")
        membership.refresh_from_db()
        assert not membership.manager

    def test_team_wheel_shows_the_rounded_average_of_each_skill(
        self, user, members, competency, skill, skill_levels, soup_factory
    ) -> None:
        """The wheel gets each skill's average, rounded to a whole level."""
        for person, level in zip([user, *members], (1, 2, 2), strict=True):
            SkillProfile.objects.create(
                profile=person.profile, skill=skill, skill_level=skill_levels[level]
            )

        soup = soup_factory(authenticated=True)

        chart_data = [
            {
                "user_id": "team",
                "skill_profile_data": [
                    {
                        "skill": skill.name,
                        "category": competency.competency_domain.name,
                        "subcategory": competency.name,
                        "skill_level": 2,
                    }
                ],
            }
        ]
        wheel_script = soup.find(tag_with_text_filter("script", "const charts"))
        assert wheel_script is not None
        assert f"const charts = {json.dumps(chart_data)};" in wheel_script.text
        assert soup.find(id="dataviz_team") is not None
        assert (
            soup.find(tag_with_text_filter("p", "rounded to the nearest")) is not None
        )

    def test_shows_a_message_when_no_member_has_assessed_their_skills(
        self, members, soup_factory
    ) -> None:
        """Explain why there is no wheel instead of showing an empty one."""
        soup = soup_factory(authenticated=True)

        message = "No team members have assessed their skills yet."
        assert soup.find(tag_with_text_filter("p", message)) is not None
        assert soup.find(id="dataviz_team") is None
        assert soup.find(tag_with_text_filter("script", "const charts")) is None
