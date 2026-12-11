"""Scan the application's HTML pages with Playwright and axe-core."""

from collections.abc import Iterable, Iterator
from json import dumps
from pprint import pformat
from urllib.parse import urlencode

import pytest
from django.conf import settings
from django.contrib.auth.mixins import AccessMixin
from django.core.management import call_command
from django.test import Client
from django.urls import URLPattern, URLResolver, get_resolver, reverse
from playwright.sync_api import Page, expect
from pytest_playwright_axe import Axe

from main.models import Event, Provider, Skill, SkillLevel, SkillProfile
from main.team_services import create_team, generate_invitation_token

pytestmark = pytest.mark.django_db(transaction=True)


class AccessibilityViolation(AssertionError):
    """Report unexpected axe results separately from setup and scanner errors."""


# Known page-content violations remaining after the shared-layout fixes in #872.
KNOWN_PAGE_VIOLATIONS = {
    "django_registration_complete": {"page-has-heading-one"},
    "django_registration_disallowed": {"page-has-heading-one"},
    "django_registration_register": {"page-has-heading-one"},
    "events": {"heading-order"},
    "get_involved": {"heading-order"},
    "index": {"heading-order"},
    "learning_providers": {"link-name"},
    "our_team": {"heading-order"},
    "password_change": {"page-has-heading-one"},
    "password_change_done": {"page-has-heading-one"},
    "profile": {"page-has-heading-one"},
    "roles": {"page-has-heading-one"},
    "self_assess": {"heading-order", "select-name"},
    "skill_detail": {"list", "page-has-heading-one"},
    "skill_levels": {"empty-heading", "heading-order"},
    "skills_and_competencies": {"heading-order"},
    "skills_profile": {"listitem"},
    "view_skill_profile": {"listitem"},
}

# Argument-free routes that are not scanned by the discovered-page tests.
EXCLUDED_URL_NAMES = {
    # Non-HTML responses or POST-only endpoints.
    "logout",
    "framework_json",
    "framework_csv",
    "download-csv-data-link",
    "download-json-data-link",
    # Redirects to self_assess or skills_profile.
    "account-overview",
    # Scanned with representative query data in test_shared_skill_profile.
    "view_skill_profile",
}

# Django auth views protected by the login_required decorator, not AccessMixin.
LOGIN_REQUIRED_URL_NAMES = {"password_change", "password_change_done"}


def _url_patterns(
    patterns: Iterable[URLPattern | URLResolver],
) -> Iterator[URLPattern]:
    """Yield non-namespaced URL patterns, skipping namespaced apps like admin."""
    for pattern in patterns:
        if isinstance(pattern, URLResolver):
            if not pattern.namespace:
                yield from _url_patterns(pattern.url_patterns)
        elif isinstance(pattern, URLPattern):
            yield pattern


def _discover_page_names() -> tuple[list[str], list[str]]:
    """Split named, argument-free routes into public and login-required pages."""
    public: set[str] = set()
    login_required: set[str] = set()
    for pattern in _url_patterns(get_resolver().url_patterns):
        if (
            not pattern.name
            or pattern.name in EXCLUDED_URL_NAMES
            or pattern.pattern.regex.groups
        ):
            continue
        view_class = getattr(pattern.callback, "view_class", None)
        requires_login = pattern.name in LOGIN_REQUIRED_URL_NAMES or (
            view_class is not None and issubclass(view_class, AccessMixin)
        )
        (login_required if requires_login else public).add(pattern.name)
    return sorted(public), sorted(login_required)


PUBLIC_PAGES, ACCOUNT_PAGES = _discover_page_names()


@pytest.fixture
def login(live_server, context):
    """Log a user into the browser using a server-side Django session."""

    def _login(user):
        client = Client()
        client.force_login(user)
        context.add_cookies(
            [
                {
                    "name": settings.SESSION_COOKIE_NAME,
                    "value": client.cookies[settings.SESSION_COOKIE_NAME].value,
                    "url": live_server.url,
                }
            ]
        )

    return _login


@pytest.fixture(autouse=True)
def accessibility_data(mocker):
    """Populate framework content and isolate remote policy Markdown requests."""
    call_command(
        "loaddata",
        settings.BASE_DIR / "direct_webapp/fixtures/framework-2-0.json",
        verbosity=0,
    )
    Event.objects.create(
        title="Framework workshop",
        start_date="2026-04-01",
        description="A workshop about the framework.",
        location="Manchester",
        event_link="https://example.com/event",
        blog="https://example.com/blog",
        contributors="Test Contributor",
    )
    for view in ("GovernancePageView", "LicensingPageView"):
        mocker.patch(
            f"main.views.page_views.{view}.get_markdown_content",
            return_value="<h2>Policy details</h2><p>Example policy content.</p>",
        )


def _load_page(page: Page, url: str) -> None:
    """Wait for the intended page and its theme stylesheet before scanning."""
    response = page.goto(url)
    assert response is not None and response.status == 200
    expect(page).to_have_url(url)
    expect(page.locator(".page-loading")).not_to_be_visible()
    assert page.evaluate(
        """() => [...document.styleSheets].some(
            sheet => sheet.href?.endsWith('/assets/css/theme.min.css')
                && sheet.cssRules.length > 0
        )"""
    ), "The theme stylesheet must load before scanning."


def _scan_page(page: Page, filename: str) -> None:
    """Generate an axe report and fail on new or stale violation expectations."""
    violations = Axe().run(
        page,
        filename=filename,
        report_on_violation_only=True,
        json_report_generated=False,
    )["violations"]
    expected = KNOWN_PAGE_VIOLATIONS.get(filename, set())
    actual = {violation["id"] for violation in violations}
    if (
        expected
        and actual == expected
        and all(
            # A heading-order regression in the header or footer must still fail.
            len(node["target"]) == 1
            and page.locator("main").locator(node["target"][0]).count() == 1
            for violation in violations
            if violation["id"] == "heading-order"
            for node in violation["nodes"]
        )
    ):
        pytest.xfail(
            f"Known page-specific axe violations: {', '.join(sorted(expected))}"
        )
    if violations or expected:
        raise AccessibilityViolation(
            f"Axe violations on {page.url}: {sorted(actual)} "
            f"(known page-specific rules: {sorted(expected)}).\n{pformat(violations)}"
        )


def check_accessibility(page: Page, url: str, filename: str) -> None:
    """Scan the intended, fully loaded page and report any axe violations."""
    _load_page(page, url)
    _scan_page(page, filename)


@pytest.mark.parametrize("page_url", PUBLIC_PAGES)
def test_public_pages(live_server, page: Page, page_url):
    """Scan public pages discovered from the URL configuration."""
    check_accessibility(page, live_server.url + reverse(page_url), page_url)


def test_shared_layout_on_mobile_in_dark_mode(live_server, page: Page):
    """Exercise shared controls at a narrow viewport and scan dark mode."""
    page.set_viewport_size({"width": 390, "height": 844})
    _load_page(page, live_server.url + reverse("learning_resources"))

    nav = page.get_by_role("navigation", name="Main")
    toggle = page.get_by_role("button", name="Toggle navigation")
    toggle.click()
    expect(nav.get_by_role("link", name="About", exact=True)).to_be_visible()

    theme_switch = page.get_by_role("switch", name="Dark mode")
    theme_switch.press("Space")
    expect(page.locator("html")).to_have_attribute("data-bs-theme", "dark")

    footer = page.get_by_role("contentinfo")
    footer.scroll_into_view_if_needed()
    back_to_top = footer.get_by_role("link", name="Scroll back to top")
    expect(back_to_top).to_be_visible()
    _scan_page(page, "learning_resources_mobile_dark")
    back_to_top.click()
    page.wait_for_function("window.scrollY === 0")


@pytest.mark.parametrize("page_url", ACCOUNT_PAGES)
def test_account_pages(live_server, page: Page, login, user, page_url):
    """Scan account forms, a populated skill profile, and team memberships."""
    SkillProfile.objects.create(
        profile=user.profile,
        skill=Skill.objects.order_by("pk")[0],
        skill_level=SkillLevel.objects.get(level=1),
    )
    create_team(user=user, name="Research team", description="A research team")
    login(user)
    check_accessibility(page, live_server.url + reverse(page_url), page_url)


@pytest.mark.parametrize(
    ("page_url", "model"),
    [("skill_detail", Skill), ("learning_provider_detail", Provider)],
)
def test_detail_pages(live_server, page: Page, page_url, model):
    """Scan populated skill and provider detail pages."""
    url = reverse(page_url, kwargs={"slug": model.objects.order_by("pk")[0].slug})
    check_accessibility(page, live_server.url + url, page_url)


def test_shared_skill_profile(live_server, page: Page):
    """Scan a shared competency wheel with representative profile data."""
    skill = Skill.objects.select_related("competency__competency_domain").first()
    assert skill is not None
    query = urlencode(
        {
            "chart_data": dumps(
                [
                    {
                        "user_id": "root",
                        "skill_profile_data": [
                            {
                                "skill": skill.name,
                                "category": skill.competency.competency_domain.name,
                                "subcategory": skill.competency.name,
                                "skill_level": 1,
                            }
                        ],
                    }
                ]
            ),
            "skill_levels": dumps(list(SkillLevel.objects.values("level", "name"))),
        }
    )
    url = live_server.url + reverse("view_skill_profile") + "?" + query
    check_accessibility(page, url, "view_skill_profile")


@pytest.mark.parametrize("page_url", ["team-invitation-link", "team-invitation-accept"])
def test_team_invitation_pages(
    live_server, page: Page, login, user, admin_user, page_url
):
    """Scan manager link generation and a non-member's invitation form."""
    team = create_team(
        user=admin_user, name="Research team", description="A research team"
    )
    kwargs = {"team_slug": team.slug}
    if page_url == "team-invitation-accept":
        kwargs["token"] = generate_invitation_token(team=team, invited_by=admin_user)
        login(user)
    else:
        login(admin_user)
    check_accessibility(
        page, live_server.url + reverse(page_url, kwargs=kwargs), page_url
    )
