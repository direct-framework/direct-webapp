# Django architecture

This guide distinguishes the current structure from the intended defaults for
contributions. It covers the server-side application; see
[Templates and styling](templates.md) for its presentation layer.

## Current structure

DIRECT is a Django project with a single application, `main`.

| Location | Responsibility |
| --- | --- |
| `direct_webapp/settings/` | Project settings, including environment-specific settings. |
| `direct_webapp/urls.py` | Project routing, delegating application routes to `main.urls`. |
| `direct_webapp/context_processors.py` | Shared template context, including the site title. |
| `main/models/framework_models.py` | The competency framework's models. |
| `main/models/user_models.py` | The custom user model, profiles, and profile skill assessments. |
| `main/signals.py` | Signal receivers, including automatic profile creation for new users. |
| `main/models/community_models.py` | Community content, including events. |
| `main/views/` | Views grouped by page, account, and data concerns. |
| `main/forms.py` | Input validation, form-driven updates, and crispy-form layouts. |
| `main/urls.py` | Named application routes grouped by concern. |
| `main/tables.py` | Django Tables definitions. |
| `main/io_resources.py` | Import/export resource definitions. |
| `main/templates/` | Django templates and reusable snippets. |
| `tests/` | Pytest tests, fixtures, and shared view-testing helpers. |

Read the relevant modules before choosing where a change belongs. The current
application does not have a mandatory service or repository layer.

## Domain orientation

The framework describes skills and their levels. A user's self-assessment is
separate from that shared framework data: `SkillProfile` associates a profile, a
skill, and a skill level. A profile can exist without a user, but every user has
exactly one profile, created automatically by a `post_save` receiver in
`main/signals.py`. Code can therefore rely on `user.profile`. Users loaded from
fixtures do not trigger this receiver, so such fixtures must include their
profiles.

The configured authentication model is `main.User`. Account views use the current
request's user for personal data. Existing access behavior includes authentication
and terms acceptance through `TermsAcceptedMixin`; inspect the relevant view and
its tests before extending that behavior.

## Team membership lifecycle

Use the functions in `main/team_services.py` to create and delete teams, generate
and accept team-wide invitation links, change member roles, remove members, and
leave teams.
Team creation and its first manager membership are saved atomically. Invitation
links expire after 24 hours, store no invitation record, and may be used by multiple
people. A link identifies its team by ID and includes the team's slug in its URL;
acceptance is rejected when that slug differs from the team's current slug. The
generating manager must still be a manager when another person accepts. Invitation
views require authentication, and membership is created only after an explicit POST
acceptance. Keep these functions in this module until the project needs enough
services to justify a package.

These operations preserve the at-least-one-manager rule and synchronize the
Guardian permissions derived from membership. Direct membership saves and deletes
also enforce the manager rule. Once created, a membership's user and team cannot
change; replace a member by removing the old membership and adding a new one.
Model saves reject changes to an existing membership's user or team. Do not use
queryset updates or bulk membership operations, which bypass the model protections
and permission synchronization. Admin inline saves promote or add managers before
demotions and removals so a manager handover can be completed in one edit. The
user admin also blocks deleting a person who is the sole manager of any team.

## Team page

Signed-in users who have accepted the terms can choose **Create team** from
**My Teams**. They enter a name and description. The team URL is generated from
the name. If the name or URL is already in use, or the name cannot produce a
usable URL, the form shows an error on the name field. Successful submission
opens the new team's page, with the creator as its only manager. Inviting
members and promoting them to manager are separate from team creation.

`TeamDetailView` shows a team at `/teams/<slug>/`. Access is checked with the
team's Guardian `view_team` object permission, so only members (and superusers)
can see it; anyone else gets a 404, so the page does not reveal whether a team
exists. The address uses the slug, which stays the same when a team is renamed.
Managers also see an **Invite members** link to the invitation link page and an
**Actions** column in the roster. They can promote members and demote other
managers from that column, and remove other members. The remove action is not
shown on a manager's own row. It opens a confirmation page and returns the
manager to the team page with a success message. The confirmation text is the
same for members and managers, and removal does not send a notification.
Removing their own manager role requires confirmation. The role-removal control
is disabled for a team's sole manager, with a message explaining that another
member must become a manager first. Role changes and member removals use
membership-based services, which keep the rule that every team has at least one
manager.

Every member sees a **Leave team** button at the bottom of the team page. It
opens a confirmation page at `/teams/<slug>/leave/`, which explains that leaving
ends the team's access to their skill profile but does not delete it, and warns
managers that invitation links they created may stop working. Confirming calls
`leave_team()` and returns the person to **My Teams**. The leave page checks
membership rather than the `view_team` permission, so superusers who can see a
team without belonging to it get a 404. The only manager cannot leave: the page
explains how to hand over management or go back to the team page to delete the
team. If the only manager submits a leave request, the server rejects it and
shows an error on the team page.

Any current manager with the team's Guardian `delete_team` object permission
sees **Delete team** at the bottom of the team page. It opens a confirmation
page at `/teams/<slug>/delete/`. Signed-in users who have accepted the terms but
are not authorised get a 404 on both GET and POST. Only a confirmed POST calls
`delete_team()`. The form includes the team ID, so a form for a deleted team
cannot delete a replacement at the same address. The service locks the team and
checks the manager membership again before deleting. Deletion removes the
team, its memberships, and its individual and group object permissions.
Existing invitation links stop working, but personal profiles and skill
assessments remain. The manager returns to **My Teams** with a success message.

The team competency wheel is drawn by `aggregate_team_skill_profile()` in
`main/team_services.py`. It averages each skill over the current members who
have assessed it, counting a selected level 0 and ignoring unassessed members.
Averages are rounded to whole levels, with halves rounding up. A skill appears
as soon as one member has assessed it.

## Defaults for new and changed code

- Extend `main` and its existing module groups by default. Discuss a genuinely
  separate domain boundary before introducing another Django application.
- Keep reusable domain rules and queries with models and querysets. Use forms for
  input validation and form-driven saves. Keep views focused on HTTP handling and
  orchestration.
- Extract a small service when an operation genuinely spans those boundaries or
  needs reuse that does not fit them. A simple flow does not need an extra layer
  merely for architectural symmetry.
- Prefer the narrowest suitable Django generic class-based view and reuse existing
  access-control mixins. A function-based view is acceptable when clearly simpler.
- Require `TermsAcceptedMixin` for login-required application views, so terms
  acceptance gates every HTTP method before application actions or object
  permission checks. Essential exceptions include terms acceptance itself and
  authentication/account-recovery flows that must work before acceptance.
- Preserve existing behavior and public contracts unless the task explicitly
  changes them. Check affected URLs, forms, templates, data responses, and tests
  together rather than treating a Python module as an isolated surface.

Existing code is evidence of local patterns, not automatic endorsement of every
implementation choice. Follow these agreed defaults for changed code without
turning a feature or fix into an unrelated refactor. This guide intentionally
does not introduce a new persistence policy; inspect existing model constraints,
validation, and form-save behavior when working in that area.
