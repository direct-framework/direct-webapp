"""Models for the core framework."""

from collections.abc import Collection
from typing import Any

from django.conf.global_settings import LANGUAGES
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.signals import m2m_changed
from django.dispatch import receiver
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _
from multiselectfield import MultiSelectField


class NamedModel(models.Model):
    """Abstract base model with name and description fields."""

    name = models.CharField(unique=True, max_length=200)
    description = models.TextField()

    class Meta:
        """Meta options to define NamedModel as abstract."""

        abstract = True

    def __str__(self) -> str:
        """Return the name of the model instance."""
        return self.name

    def save(self, **kwargs: Any) -> None:
        """Override save method to run a full validation before saving."""
        self.full_clean()
        super().save(**kwargs)


class SluggedModel(NamedModel):
    """Abstract base model with slug field."""

    slug = models.SlugField(
        unique=True,
        max_length=200,
        blank=True,
        help_text=_("Leave blank to generate automatically from the name."),
    )

    class Meta:
        """Meta options to define SluggedModel as abstract."""

        abstract = True

    def validate_unique(self, exclude: Collection[str] | None = None) -> None:
        """Validate the auto-generated slug field."""
        if not self.slug:
            self.slug = slugify(self.name)
        try:
            super().validate_unique(exclude=exclude)
        except ValidationError as e:
            message_dict = {k: "".join(v) for k, v in e.message_dict.items()}
            if "slug" in message_dict:
                message_dict["slug"] = (
                    _(message_dict["slug"])
                    + f" Auto-generated slug '{self.slug}' already exists"
                )

            raise ValidationError(message_dict) from e

    def save(self, **kwargs: Any) -> None:
        """Override save method to auto-generate slug from name if not provided."""
        if not self.slug:
            all_fields = [f.name for f in self._meta.get_fields()]
            all_fields.remove("slug")
            self.validate_unique(exclude=all_fields)

        super().save(**kwargs)


class CompetencyDomain(SluggedModel):
    """Model for competency domains."""

    class Meta:
        """Meta options for CompetencyDomain model."""

        ordering = ("rank", "name")

    rank = models.PositiveSmallIntegerField(blank=True, default=1000)


class Competency(SluggedModel):
    """Model for competencies."""

    class Meta:
        """Meta options for Competency model."""

        verbose_name_plural = "competencies"
        ordering = ("rank", "name")

    competency_domain = models.ForeignKey(CompetencyDomain, on_delete=models.CASCADE)
    rank = models.PositiveSmallIntegerField(blank=True, default=1000)


class Provider(SluggedModel):
    """Model for providers."""

    url = models.URLField(max_length=500, blank=True, null=True)
    ror = models.URLField(max_length=500, blank=True, null=True)
    # Make description non-mandatory
    description = models.TextField(blank=True, null=True)  # type: ignore[assignment]


class LearningResource(SluggedModel):
    """Model for learning resources."""

    language = MultiSelectField(max_length=7, choices=LANGUAGES, default=["en"])
    url = models.URLField(max_length=500, blank=True, null=True)
    provider = models.ForeignKey(
        Provider, on_delete=models.SET_NULL, null=True, blank=True
    )
    # Make description non-mandatory
    description = models.TextField(blank=True, null=True)  # type: ignore[assignment]


class ToolLanguageMethodology(SluggedModel):
    """Model for tools, languages and methodologies."""

    class Meta:
        """Meta options for Tool model."""

        verbose_name = _("Tool, language or methodology")
        verbose_name_plural = _("Tools, languages and methodologies")

    class Kind(models.TextChoices):
        """Enumeration of Kind choices."""

        TOOL = "tool", "Computational tool"
        LANGUAGE = "language", "Programming or data language"
        METHODOLOGY = "methodology", "Methodology"

    kind = models.CharField(max_length=12, choices=Kind, default=Kind.TOOL)
    url = models.URLField(max_length=500, blank=True, null=True)
    learning_resources = models.ManyToManyField(LearningResource, blank=True)


class Skill(SluggedModel):
    """Model for skills."""

    class Meta:
        """Meta options for Skill model."""

        ordering = ("rank", "name")

    competency = models.ForeignKey(Competency, on_delete=models.CASCADE)
    tools = models.ManyToManyField(
        ToolLanguageMethodology,
        blank=True,
        verbose_name="tools, languages and methodologies",
    )
    learning_resources = models.ManyToManyField(LearningResource, blank=True)
    related_skills = models.ManyToManyField("self", blank=True)
    rank = models.PositiveSmallIntegerField(blank=True, default=1000)

    def __str__(self) -> str:
        """Return the name of the skill and the competency."""
        return self.name + " (" + self.competency.name + ")"


class Role(SluggedModel):
    """Professional function with curated competency relevance."""

    _pending_secondary_domain_ids: set[int] | None = None

    alternative_names = models.JSONField(default=list, blank=True)
    description = models.TextField(blank=True)
    primary_competency_domain = models.ForeignKey(
        CompetencyDomain,
        on_delete=models.PROTECT,
        related_name="primary_roles",
    )
    secondary_competency_domains = models.ManyToManyField(
        CompetencyDomain,
        blank=True,
        related_name="secondary_roles",
    )
    competencies = models.ManyToManyField(
        Competency,
        blank=True,
        related_name="roles",
    )

    def clean(self) -> None:
        """Require a primary domain and keep it distinct from secondary domains."""
        super().clean()
        if self._pending_secondary_domain_ids is not None:
            has_primary_as_secondary = (
                self.primary_competency_domain_id in self._pending_secondary_domain_ids
            )
        else:
            has_primary_as_secondary = bool(
                self.pk
                and self.secondary_competency_domains.filter(
                    pk=self.primary_competency_domain_id
                ).exists()
            )
        if has_primary_as_secondary:
            raise ValidationError(
                {
                    "secondary_competency_domains": (
                        "A secondary competency domain must be distinct "
                        "from the primary competency domain."
                    )
                }
            )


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
            if role.primary_competency_domain_id == instance.pk:
                raise ValidationError(
                    "A secondary competency domain must be distinct "
                    "from the primary competency domain."
                )
    elif isinstance(instance, Role):
        if instance.primary_competency_domain_id in pk_set:
            raise ValidationError(
                "A secondary competency domain must be distinct "
                "from the primary competency domain."
            )


class SkillLevel(NamedModel):
    """Model for skill levels."""

    level = models.PositiveSmallIntegerField(unique=True)
    short_description = models.CharField(max_length=200)
    focus = models.TextField(default="", blank=True)
