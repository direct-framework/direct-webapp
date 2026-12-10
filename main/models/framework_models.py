"""Models for the core framework."""

from collections.abc import Collection
from typing import Any

from django.conf.global_settings import LANGUAGES
from django.core.exceptions import ValidationError
from django.db import models, transaction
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


class SluggedBaseModel(models.Model):
    """Abstract base model with shared slug generation and validation."""

    slug = models.SlugField(
        unique=True,
        max_length=200,
        blank=True,
        help_text=_("Leave blank to generate automatically from the name."),
    )

    class Meta:
        """Meta options to define SluggedBaseModel as abstract."""

        abstract = True

    def slug_source(self) -> str:
        """Return the text used to generate a slug."""
        raise NotImplementedError

    def validate_unique(self, exclude: Collection[str] | None = None) -> None:
        """Validate the auto-generated slug field."""
        if not self.slug:
            self.slug = slugify(self.slug_source())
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


class SluggedModel(SluggedBaseModel, NamedModel):
    """Abstract named model with a slug."""

    class Meta:
        """Meta options to define SluggedModel as abstract."""

        abstract = True

    def slug_source(self) -> str:
        """Generate the slug from the model's name."""
        return self.name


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


class RoleTitle(SluggedBaseModel):
    """A title shared by one or more Roles."""

    name = models.CharField(unique=True, max_length=200)

    def slug_source(self) -> str:
        """Provide the title to the shared slug generation rules."""
        return self.name

    def __str__(self) -> str:
        """Return the title."""
        return self.name

    def clean(self) -> None:
        """Protect titles that are the current name of a linked Role."""
        super().clean()
        if self.pk:
            previous = (
                RoleTitle.objects.filter(pk=self.pk).values("name", "slug").first()
            )
            if (
                previous
                and (previous["name"] != self.name or previous["slug"] != self.slug)
                and self.roles.filter(name=previous["name"]).exists()
            ):
                raise ValidationError(
                    "A Role's current-name title cannot be changed here."
                )

    def save(self, **kwargs: Any) -> None:
        """Validate the title before saving."""
        self.full_clean()
        super().save(**kwargs)


class Role(SluggedModel):
    """Professional function with curated competency relevance."""

    _titles_to_cleanup: list[int]

    alternative_names = models.ManyToManyField(
        RoleTitle,
        blank=True,
        related_name="roles",
    )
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

    @staticmethod
    def validate_secondary_domains(
        primary: int | str | None, secondary: Collection[int] | Collection[str]
    ) -> None:
        """Reject a primary domain among the proposed secondary domains."""
        if primary is not None and primary != "" and primary in secondary:
            raise ValidationError(
                "A secondary competency domain must be distinct "
                "from the primary competency domain."
            )

    def clean(self) -> None:
        """Validate the title that will be created for the Role's name."""
        super().clean()
        if self.name and not RoleTitle.objects.filter(name=self.name).exists():
            try:
                RoleTitle(name=self.name).full_clean()
            except ValidationError as error:
                raise ValidationError({"name": error.messages}) from error

    def save(self, **kwargs: Any) -> None:
        """Save the Role and link a title for its current name atomically."""
        with transaction.atomic():
            super().save(**kwargs)
            title, _ = RoleTitle.objects.get_or_create(name=self.name)
            self.alternative_names.add(title)


class SkillLevel(NamedModel):
    """Model for skill levels."""

    level = models.PositiveSmallIntegerField(unique=True)
    short_description = models.CharField(max_length=200)
    focus = models.TextField(default="", blank=True)
