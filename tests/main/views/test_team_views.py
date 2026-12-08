"""Test suite for team views."""

import json
from http import HTTPStatus
from urllib import parse as parseUrl

import pytest
from bs4 import Tag
from django.urls import reverse
from pytest_django.asserts import assertContains

from main.models import SkillProfile, TeamMembership, User
from main.team_services import create_team, generate_invitation_token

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

    @staticmethod
    def _action_cells(soup) -> dict[str, Tag]:
        """Return each roster row's Actions cell, keyed by the member's name."""
        return {
            row.select("td")[0].get_text(strip=True): row.select("td")[2]
            for row in soup.select("table tbody tr")
        }

    def test_manager_gets_the_role_change_that_fits_each_member(
        self, django_user_model, members, soup_factory
    ) -> None:
        """Managers can promote members, demote managers and step down themselves."""
        other_manager = django_user_model.objects.create_user(
            username="brown", first_name="Alice", last_name="Brown"
        )
        memberships = {
            "Alice Brown": TeamMembership.objects.create(
                user=other_manager, team=self.team, manager=True
            ),
            "member-0": TeamMembership.objects.get(team=self.team, user=members[0]),
        }

        cells = self._action_cells(soup_factory(authenticated=True))

        for name, label, wanted_role in (
            ("Alice Brown", "Remove manager role", "false"),
            ("member-0", "Make manager", "true"),
        ):
            form = cells[name].find("form")
            assert form is not None
            wanted = form.find("input", attrs={"name": "manager"})
            button = form.find("button")
            assert wanted is not None
            assert button is not None
            assert form["method"] == "post"
            assert form["action"] == reverse(
                "team-member-role",
                kwargs={
                    "team_slug": self.team.slug,
                    "membership_id": memberships[name].pk,
                },
            )
            assert wanted["value"] == wanted_role
            # The name is hidden on screen but tells screen readers which row it is.
            assert button.get_text(strip=True) == f"{label}: {name}"
            assert button.select_one(".visually-hidden") is not None
        own_cell = cells["test user"]
        step_down_link = own_cell.find("a")
        assert step_down_link is not None
        assert own_cell.find("form") is None
        assert step_down_link["href"] == reverse(
            "team-step-down", kwargs={"team_slug": self.team.slug}
        )

    def test_only_manager_is_told_why_they_cannot_remove_their_role(
        self, members, auth_soup
    ) -> None:
        """A team's only manager gets a disabled button and an explanation."""
        own_cell = self._action_cells(auth_soup)["test user"]

        assert own_cell.select_one("button[disabled]") is not None
        assert own_cell.find("form") is None
        assert own_cell.find("a") is None
        assert (
            "A team needs at least one manager. Make another member a manager first."
            in own_cell.get_text(" ", strip=True)
        )

    def test_regular_members_do_not_see_role_actions(
        self, client, members, soup_factory
    ) -> None:
        """Regular members see the roster without any way to change roles."""
        client.force_login(members[0])

        roster = soup_factory().find("table")

        assert [th.get_text(strip=True) for th in roster.select("thead th")] == [
            "Name",
            "Role",
        ]
        assert roster.find("form") is None
        assert roster.find("button") is None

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


@pytest.mark.django_db
class TestTeamMemberRoleView(LoginRequiredMixin):
    """Test promoting and demoting team members from the team page."""

    @pytest.fixture(autouse=True)
    def create_team_for_view(self, user, django_user_model) -> None:
        """Create a team managed by the default user, with one regular member."""
        self.team = create_team(
            user=user, name="Research team", description="Role change tests"
        )
        self.manager_membership = TeamMembership.objects.get(team=self.team, user=user)
        self.member = django_user_model.objects.create_user(
            username="member", first_name="Alice", last_name="Brown", agreed_to_tos=True
        )
        self.membership = TeamMembership.objects.create(
            user=self.member, team=self.team
        )

    def _get_url(self, membership: TeamMembership | None = None, **kwargs) -> str:
        return reverse(
            "team-member-role",
            kwargs={
                "team_slug": self.team.slug,
                "membership_id": (membership or self.membership).pk,
            },
        )

    @staticmethod
    def _is_manager(membership: TeamMembership) -> bool:
        """Return the manager flag currently saved for a membership."""
        return TeamMembership.objects.get(pk=membership.pk).manager

    @staticmethod
    def _messages(response) -> list[tuple[str, str]]:
        """Return the level and text of each message shown on the page."""
        return [
            (message.level_tag, str(message))
            for message in response.context["messages"]
        ]

    def test_manager_promotes_then_demotes_a_member(self, client_logged_in) -> None:
        """A manager can give and take away another member's manager role."""
        team_page = reverse("team-detail", kwargs={"slug": self.team.slug})

        response = client_logged_in.post(
            self._get_url(), {"manager": "true"}, follow=True
        )

        assert response.redirect_chain == [(team_page, HTTPStatus.FOUND)]
        assert self._messages(response) == [
            ("success", "Alice Brown is now a manager.")
        ]
        assertContains(response, "alert-success")
        assert self._is_manager(self.membership)
        assert self.member.has_perm("main.manage_team_members", self.team)

        response = client_logged_in.post(
            self._get_url(), {"manager": "false"}, follow=True
        )

        assert self._messages(response) == [
            ("success", "Alice Brown is no longer a manager.")
        ]
        assert not self._is_manager(self.membership)
        assert not self.member.has_perm("main.manage_team_members", self.team)

    def test_asking_for_the_role_a_member_already_has_changes_nothing(
        self, client_logged_in
    ) -> None:
        """A repeated or out-of-date request cannot switch a role back."""
        response = client_logged_in.post(
            self._get_url(), {"manager": "false"}, follow=True
        )

        assert self._messages(response) == [
            ("success", "Alice Brown is no longer a manager.")
        ]
        assert not self._is_manager(self.membership)

    def test_last_manager_cannot_be_demoted(self, client_logged_in) -> None:
        """The team page explains why its only manager keeps the role."""
        response = client_logged_in.post(
            self._get_url(self.manager_membership), {"manager": "false"}, follow=True
        )

        assert self._messages(response) == [
            ("error", "A team must retain at least one manager.")
        ]
        assertContains(response, "alert-danger")
        assert self._is_manager(self.manager_membership)

    def test_manager_removes_their_own_role_when_another_manager_remains(
        self, client_logged_in
    ) -> None:
        """A manager who steps down stays in the team and is told what happened."""
        self.membership.manager = True
        self.membership.save()

        response = client_logged_in.post(
            self._get_url(self.manager_membership), {"manager": "false"}, follow=True
        )

        assert response.status_code == HTTPStatus.OK
        assert self._messages(response) == [
            ("success", "You are no longer a manager of this team.")
        ]
        assert not self._is_manager(self.manager_membership)

    def test_only_managers_can_change_roles(self, client, django_user_model) -> None:
        """Regular members and people outside the team cannot tell the view exists."""
        outsider = django_user_model.objects.create_user(
            username="outsider", agreed_to_tos=True
        )

        for person in (self.member, outsider):
            client.force_login(person)
            response = client.post(self._get_url(), {"manager": "true"})

            assert response.status_code == HTTPStatus.NOT_FOUND
            assert b"404 - Page Not Found" in response.content
        assert not self._is_manager(self.membership)

    def test_membership_must_belong_to_the_team(
        self, client_logged_in, django_user_model
    ) -> None:
        """A manager cannot change a role in a team they do not manage."""
        other_manager = django_user_model.objects.create_user(username="other-manager")
        other_team = create_team(
            user=other_manager, name="Other team", description="Not managed by us"
        )
        other_membership = TeamMembership.objects.create(
            user=self.member, team=other_team
        )

        response = client_logged_in.post(
            self._get_url(other_membership), {"manager": "true"}
        )

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert not self._is_manager(other_membership)

    def test_request_must_be_a_post_naming_the_wanted_role(
        self, client_logged_in
    ) -> None:
        """Reject requests that do not say which role the member should have."""
        assert (
            client_logged_in.get(self._get_url()).status_code
            == HTTPStatus.METHOD_NOT_ALLOWED
        )
        for data in ({}, {"manager": "yes"}):
            response = client_logged_in.post(self._get_url(), data)

            assert response.status_code == HTTPStatus.BAD_REQUEST
        assert not self._is_manager(self.membership)

    def test_user_must_accept_terms_before_changing_roles(self, client, user) -> None:
        """Terms acceptance gates role changes."""
        user.agreed_to_tos = False
        user.save(update_fields=["agreed_to_tos"])
        client.force_login(user)

        response = client.post(self._get_url(), {"manager": "true"})

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("terms_acceptance")
        assert not self._is_manager(self.membership)


@pytest.mark.django_db
class TestTeamStepDownView(LoginRequiredMixin, BS4Mixin):
    """Test the page confirming that a manager wants to remove their own role."""

    @pytest.fixture(autouse=True)
    def create_team_for_view(self, user) -> None:
        """Create a team managed by the default user."""
        self.team = create_team(
            user=user, name="Research team", description="Step down tests"
        )

    def _get_url(self, **kwargs) -> str:
        return reverse("team-step-down", kwargs={"team_slug": self.team.slug})

    def test_confirming_posts_the_managers_own_demotion(self, user, auth_soup) -> None:
        """The page explains the change and submits it to the role view."""
        membership = TeamMembership.objects.get(team=self.team, user=user)

        heading = auth_soup.find("h1")
        confirm = auth_soup.find(
            tag_with_text_filter("button", "Remove my manager role")
        )
        form = confirm.find_parent("form")
        cancel_link = auth_soup.find(tag_with_text_filter("a", "Cancel"))

        assert heading.get_text(strip=True) == (
            "Remove your manager role in Research team?"
        )
        assert form["action"] == reverse(
            "team-member-role",
            kwargs={"team_slug": self.team.slug, "membership_id": membership.pk},
        )
        assert form["method"] == "post"
        assert form.find("input", attrs={"name": "manager"})["value"] == "false"
        assert cancel_link["href"] == reverse(
            "team-detail", kwargs={"slug": self.team.slug}
        )

    def test_only_the_teams_managers_can_open_the_page(
        self, client, admin_client, django_user_model
    ) -> None:
        """Nobody without a manager role in this team has one to remove."""
        member = django_user_model.objects.create_user(
            username="member", agreed_to_tos=True
        )
        TeamMembership.objects.create(user=member, team=self.team)
        outsider = django_user_model.objects.create_user(
            username="outsider", agreed_to_tos=True
        )

        for person in (member, outsider):
            client.force_login(person)

            assert client.get(self._get_url()).status_code == HTTPStatus.NOT_FOUND
        # A superuser can manage any team, but is not a manager of this one.
        assert admin_client.get(self._get_url()).status_code == HTTPStatus.NOT_FOUND

    def test_user_must_accept_terms_before_opening_the_page(self, client, user) -> None:
        """Terms acceptance gates the confirmation page."""
        user.agreed_to_tos = False
        user.save(update_fields=["agreed_to_tos"])
        client.force_login(user)

        response = client.get(self._get_url())

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("terms_acceptance")
