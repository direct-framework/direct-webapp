"""Urls module for the main app."""

from django.urls import include, path
from django_registration.backends.one_step.views import RegistrationView

from . import views
from .forms import RegistrationForm

framework_patterns = [
    path("", views.FrameworkOverviewPageView.as_view(), name="framework"),
    path(
        "overview", views.FrameworkOverviewPageView.as_view(), name="framework_overview"
    ),
    path(
        "skills_and_competencies/",
        views.SkillsAndCompetenciesPageView.as_view(),
        name="skills_and_competencies",
    ),
    path("skill-levels/", views.SkillLevelsPageView.as_view(), name="skill_levels"),
    path(
        "learning-providers/",
        views.LearningProvidersPageView.as_view(),
        name="learning_providers",
    ),
    path(
        "learning-providers/<slug:slug>/",
        views.LearningProviderDetailPageView.as_view(),
        name="learning_provider_detail",
    ),
    path(
        "learning-resources/",
        views.LearningResourcesPageView.as_view(),
        name="learning_resources",
    ),
    path(
        "tools-languages-methodologies/",
        views.ToolsLanguagesMethodologiesPageView.as_view(),
        name="tools_languages_methodologies",
    ),
    path("roles/", views.RolesPageView.as_view(), name="roles"),
    path("skills/<slug:slug>/", views.SkillPageView.as_view(), name="skill_detail"),
]

accounts_patterns = [
    path("self-assess/", views.SelfAssessPageView.as_view(), name="self_assess"),
    path("skills-profile/", views.SkillProfileView.as_view(), name="skills_profile"),
    path("profile/", views.UserUpdateView.as_view(), name="profile"),
    path("overview/", views.AccountOverviewView.as_view(), name="account-overview"),
    path("teams/", views.MyTeamsPageView.as_view(), name="my_teams"),
    path("teams/create/", views.TeamCreateView.as_view(), name="team-create"),
    path(
        "download-skills-data/csv/",
        views.DownloadSkillProfileDataCsvView.as_view(),
        name="download-csv-data-link",
    ),
    path(
        "download-skills-data/json/",
        views.DownloadSkillProfileDataJSONView.as_view(),
        name="download-json-data-link",
    ),
]

policies_patterns = [
    path("privacy/", views.PrivacyPageView.as_view(), name="privacy"),
    path("terms/", views.TermsPageView.as_view(), name="terms"),
    path("governance/", views.GovernancePageView.as_view(), name="governance"),
    path("licensing/", views.LicensingPageView.as_view(), name="licensing"),
]

urlpatterns = [
    path("", views.IndexPageView.as_view(), name="index"),
    path(
        "accounts/register/",
        RegistrationView.as_view(form_class=RegistrationForm),
        name="django_registration_register",
    ),
    path("accounts/", include("django_registration.backends.one_step.urls")),
    path("accounts/", include("django.contrib.auth.urls")),
    path("accounts/", include(accounts_patterns)),
    path("teams/<slug:slug>/", views.TeamDetailView.as_view(), name="team-detail"),
    path(
        "teams/<slug:team_slug>/invitation-link/",
        views.TeamInvitationLinkView.as_view(),
        name="team-invitation-link",
    ),
    path(
        "teams/<slug:team_slug>/members/<int:membership_id>/role/",
        views.TeamMemberRoleView.as_view(),
        name="team-member-role",
    ),
    path(
        "teams/<slug:team_slug>/members/<int:membership_id>/remove/",
        views.TeamMemberRemovalView.as_view(),
        name="team-member-remove",
    ),
    path(
        "teams/<slug:team_slug>/members/confirm-manager-role-removal/",
        views.TeamManagerRoleConfirmationView.as_view(),
        name="team-manager-demotion-confirmation",
    ),
    path(
        "teams/<slug:team_slug>/leave/",
        views.TeamLeaveView.as_view(),
        name="team-leave",
    ),
    path(
        "teams/<slug:team_slug>/delete/",
        views.TeamDeleteView.as_view(),
        name="team-delete",
    ),
    path(
        "teams/<slug:team_slug>/invitations/<str:token>/",
        views.TeamInvitationAcceptView.as_view(),
        name="team-invitation-accept",
    ),
    path("about/", views.AboutPageView.as_view(), name="about"),
    path(
        "terms-acceptance/",
        views.TermsAcceptanceView.as_view(),
        name="terms_acceptance",
    ),
    path("framework/", include(framework_patterns)),
    path("policies/", include(policies_patterns)),
    path("our-team/", views.TeamPageView.as_view(), name="our_team"),
    path("get-involved/", views.GetInvolvedPageView.as_view(), name="get_involved"),
    path("events/", views.EventsPageView.as_view(), name="events"),
    path("framework-json/", views.FrameworkJSONView.as_view(), name="framework_json"),
    path("framework-csv/", views.FrameworkCSVView.as_view(), name="framework_csv"),
    path(
        "view_skill_profile/",
        views.ViewSkillProfilePageView.as_view(),
        name="view_skill_profile",
    ),
]
