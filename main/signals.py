"""Signal receivers for the main app."""

from typing import Any

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.signals import m2m_changed, post_delete, post_save, pre_delete
from django.dispatch import receiver
from guardian.models import UserObjectPermission
from guardian.shortcuts import assign_perm, remove_perm

from .models import (
    CompetencyDomain,
    Profile,
    Role,
    RoleTitle,
    Team,
    TeamMembership,
    User,
)


@receiver(m2m_changed, sender=Role.alternative_names.through)
def protect_role_canonical_title(
    sender: type[models.Model],
    instance: Role | RoleTitle,
    action: str,
    pk_set: set[int] | None,
    reverse: bool,
    **kwargs: Any,
) -> None:
    """Prevent unlinking a Role's current name through either relation manager."""
    if action in {"post_remove", "post_clear"}:
        title_ids = {instance.pk} if reverse else (pk_set or set())
        RoleTitle.objects.filter(pk__in=title_ids, roles__isnull=True).delete()
        return
    if action not in {"pre_remove", "pre_clear"}:
        return
    if reverse and isinstance(instance, RoleTitle):
        roles = instance.roles.all()
        if action == "pre_remove":
            roles = roles.filter(pk__in=pk_set or set())
        if roles.filter(name=instance.name).exists():
            raise ValidationError("A Role must retain its current name as a title.")
    elif isinstance(instance, Role):
        titles = instance.alternative_names.filter(name=instance.name)
        if action == "pre_remove":
            titles = titles.filter(pk__in=pk_set or set())
        if titles.exists():
            raise ValidationError("A Role must retain its current name as a title.")


@receiver(pre_delete, sender=Role)
def collect_role_titles(sender: type[Role], instance: Role, **kwargs: Any) -> None:
    """Remember titles before Django removes a deleted Role's links."""
    instance._titles_to_cleanup = list(
        instance.alternative_names.values_list("pk", flat=True)
    )


@receiver(pre_delete, sender=RoleTitle)
def prevent_deleting_canonical_title(
    sender: type[RoleTitle], instance: RoleTitle, **kwargs: Any
) -> None:
    """Prevent deletion of a title that is a linked Role's current name."""
    if instance.roles.filter(name=instance.name).exists():
        raise ValidationError("A Role's current name cannot be deleted.")


@receiver(post_delete, sender=Role)
def delete_orphaned_role_titles(
    sender: type[Role], instance: Role, **kwargs: Any
) -> None:
    """Delete titles whose last Role has been deleted."""
    RoleTitle.objects.filter(
        pk__in=instance._titles_to_cleanup, roles__isnull=True
    ).delete()


@receiver(m2m_changed, sender=Role.secondary_competency_domains.through)
def validate_role_secondary_domains(
    sender: type[models.Model],
    instance: Role | CompetencyDomain,
    action: str,
    pk_set: set[int] | None,
    reverse: bool,
    **kwargs: Any,
) -> None:
    """Reject adding the primary domain to a Role's secondary domains."""
    if action != "pre_add" or not pk_set:
        return
    if reverse:
        if not isinstance(instance, CompetencyDomain):
            return
        for role in Role.objects.filter(pk__in=pk_set):
            Role.validate_secondary_domains(
                role.primary_competency_domain_id, {instance.pk}
            )
    elif isinstance(instance, Role):
        Role.validate_secondary_domains(instance.primary_competency_domain_id, pk_set)


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def create_user_profile(
    sender: type[User], instance: User, created: bool, raw: bool, **kwargs: Any
) -> None:
    """Create a profile for each newly created user.

    Raw saves from fixture loading are skipped, so fixtures that contain users
    must also contain their profiles.
    """
    if created and not raw:
        Profile.objects.create(user=instance)


TEAM_PERMISSIONS = (
    "view_team",
    "change_team",
    "delete_team",
    "view_team_member_profiles",
    "manage_team_members",
)
MANAGER_PERMISSIONS = TEAM_PERMISSIONS[1:]


def synchronize_team_membership_permissions(
    membership: TeamMembership, *, manager: bool
) -> None:
    """Recompute a member's permissions for a team from their manager role."""
    for codename in TEAM_PERMISSIONS:
        remove_perm(f"main.{codename}", membership.user, membership.team)

    codenames = ("view_team", *MANAGER_PERMISSIONS) if manager else ("view_team",)
    for codename in codenames:
        assign_perm(f"main.{codename}", membership.user, membership.team)


def remove_team_membership_permissions(membership: TeamMembership) -> None:
    """Remove every permission derived from a deleted membership."""
    for codename in TEAM_PERMISSIONS:
        remove_perm(f"main.{codename}", membership.user, membership.team)


@receiver(post_save, sender=TeamMembership)
def team_membership_saved(
    sender: type[TeamMembership],
    instance: TeamMembership,
    raw: bool = False,
    **kwargs: Any,
) -> None:
    """Synchronize permissions when a membership is saved."""
    if not raw:
        synchronize_team_membership_permissions(instance, manager=instance.manager)


@receiver(post_delete, sender=TeamMembership)
def team_membership_deleted(
    sender: type[TeamMembership], instance: TeamMembership, **kwargs: Any
) -> None:
    """Remove team permissions when a membership is deleted."""
    remove_team_membership_permissions(instance)


@receiver(pre_delete, sender=Team)
def team_deleted(sender: type[Team], instance: Team, **kwargs: Any) -> None:
    """Remove generic Guardian permissions before the team is deleted."""
    content_type = ContentType.objects.get_for_model(instance)
    UserObjectPermission.objects.filter(
        content_type=content_type, object_pk=str(instance.pk)
    ).delete()


@receiver(pre_delete, sender=settings.AUTH_USER_MODEL)
def prevent_deleting_last_team_manager(
    sender: type[User], instance: User, **kwargs: Any
) -> None:
    """Keep user deletion from leaving any team without a manager."""
    for membership in TeamMembership.objects.filter(user=instance, manager=True).only(
        "team_id"
    ):
        if (
            not TeamMembership.objects.filter(team_id=membership.team_id, manager=True)
            .exclude(user=instance)
            .exists()
        ):
            raise ValidationError("A team must retain at least one manager.")
