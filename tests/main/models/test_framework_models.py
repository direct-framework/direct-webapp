"""Test suite for the framework related models."""

import pytest
from django.core.exceptions import ValidationError
from django.db import models, transaction

from main.models import (
    Competency,
    CompetencyDomain,
    LearningResource,
    NamedModel,
    Provider,
    Role,
    RoleTitle,
    Skill,
    SkillLevel,
    SluggedModel,
    ToolLanguageMethodology,
)


def test_named_model(mocker) -> None:
    """Test the abstract NamedModel provides correct behaviour to children."""

    class TestModel(NamedModel):
        class Meta:
            app_label = "test_abstract_model"

    instance = TestModel(name="Test Name", description="Test Description")
    assert instance.name == str(instance) == "Test Name"
    assert instance.description == "Test Description"

    # Test save method calls clean_fields to validate the data
    mock_save = mocker.patch.object(models.Model, "save", autospec=True)
    mock_full_clean = mocker.patch.object(models.Model, "full_clean", autospec=True)
    instance.save()
    mock_save.assert_called_once()
    mock_full_clean.assert_called_once_with(instance)


def test_slugged_model(mocker) -> None:
    """Test the abstract SluggedModel provides correct behaviour to children."""

    class TestModel(SluggedModel):
        class Meta:
            app_label = "test_abstract_model"

    instance = TestModel(name="Test Name", description="Test Description")
    assert instance.name == str(instance) == "Test Name"
    assert instance.description == "Test Description"
    assert instance.slug == ""

    # Test save method calls validate_unique to auto-generate slug
    mock_save = mocker.patch.object(NamedModel, "save", autospec=True)
    mock_val_unique = mocker.patch.object(NamedModel, "validate_unique", autospec=True)
    instance.save()
    assert instance.slug == "test-name"
    mock_save.assert_called_once()
    mock_val_unique.assert_called_once_with(
        instance, exclude=["id", "name", "description"]
    )


@pytest.mark.django_db
def test_slug_collision(competency_domain: CompetencyDomain) -> None:
    """Test that slug collision edge cases are handled by validate_unique."""
    with pytest.raises(
        ValidationError, match=r"Auto-generated slug 'competency-domain' already exists"
    ):
        CompetencyDomain(
            name="Competency-Domain", description="Description"
        ).validate_unique()


@pytest.mark.django_db
def test_competency_model(
    competency_domain: CompetencyDomain, competency: Competency
) -> None:
    """Test the Competency model."""
    assert isinstance(competency_domain, SluggedModel)
    assert competency_domain.name == str(competency_domain) == "Competency Domain"
    assert competency_domain.description == "A competency domain"
    assert competency_domain.slug == "competency-domain"

    assert isinstance(competency, SluggedModel)
    assert competency.name == str(competency) == "Competency"
    assert competency.description == "A competency"
    assert competency.slug == "competency"
    assert competency.competency_domain == competency_domain


@pytest.mark.django_db
def test_role_save_adds_current_name_as_title(
    competency_domain: CompetencyDomain,
) -> None:
    """A newly saved Role has a title matching its current name."""
    role = Role.objects.create(
        name="Research Software Engineer",
        primary_competency_domain=competency_domain,
    )

    assert list(role.alternative_names.values_list("name", flat=True)) == [
        "Research Software Engineer"
    ]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "operation", ["remove", "clear", "reverse_remove", "reverse_clear"]
)
def test_canonical_title_cannot_be_unlinked(
    competency_domain: CompetencyDomain, operation: str
) -> None:
    """The current Role name remains linked through either side of the relation."""
    role = Role.objects.create(
        name="Researcher", primary_competency_domain=competency_domain
    )
    title = role.alternative_names.get(name="Researcher")

    with pytest.raises(ValidationError), transaction.atomic():
        if operation == "remove":
            role.alternative_names.remove(title)
        elif operation == "clear":
            role.alternative_names.clear()
        elif operation == "reverse_remove":
            title.roles.remove(role)
        else:
            title.roles.clear()

    assert role.alternative_names.filter(pk=title.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["remove", "reverse_remove", "delete_role"])
def test_unlinked_titles_are_deleted_only_after_the_last_role(
    competency_domain: CompetencyDomain, operation: str
) -> None:
    """Unlinking one Role preserves a shared title until its final link is gone."""
    first = Role.objects.create(
        name="First", primary_competency_domain=competency_domain
    )
    second = Role.objects.create(
        name="Second", primary_competency_domain=competency_domain
    )
    shared = RoleTitle.objects.create(name="Shared")
    first.alternative_names.add(shared)
    second.alternative_names.add(shared)

    first.alternative_names.remove(shared)
    assert RoleTitle.objects.filter(pk=shared.pk).exists()

    if operation == "remove":
        second.alternative_names.remove(shared)
    elif operation == "reverse_remove":
        shared.roles.remove(second)
    else:
        second.delete()

    assert not RoleTitle.objects.filter(pk=shared.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "operation", ["edit", "edit_slug", "delete", "queryset_delete"]
)
def test_canonical_title_cannot_be_changed_or_deleted(
    competency_domain: CompetencyDomain, operation: str
) -> None:
    """A title used as a Role's name cannot be edited or deleted."""
    role = Role.objects.create(
        name="Researcher", primary_competency_domain=competency_domain
    )
    title = role.alternative_names.get(name="Researcher")

    with pytest.raises(ValidationError), transaction.atomic():
        if operation == "edit":
            title.name = "Scientist"
            title.save()
        elif operation == "edit_slug":
            title.slug = "scientist"
            title.save()
        elif operation == "delete":
            title.delete()
        else:
            RoleTitle.objects.filter(pk=title.pk).delete()

    assert role.alternative_names.filter(name="Researcher").exists()


@pytest.mark.django_db
def test_role_validation_and_rename_keep_slug(
    competency_domain: CompetencyDomain,
) -> None:
    """A Role keeps its canonical slug and cannot repeat its primary domain."""
    role = Role.objects.create(
        name="Research Software Engineer",
        description="Supports research software.",
        primary_competency_domain=competency_domain,
    )
    with pytest.raises(ValidationError, match="secondary"):
        with transaction.atomic():
            role.secondary_competency_domains.add(competency_domain)
    role.name = "Renamed Role"
    role.save()

    assert role.slug == "research-software-engineer"
    assert set(role.alternative_names.values_list("name", flat=True)) == {
        "Research Software Engineer",
        "Renamed Role",
    }


@pytest.mark.django_db
def test_role_reuses_shared_title_and_rejects_slug_collision(
    competency_domain: CompetencyDomain,
) -> None:
    """Roles reuse exact titles, but distinct titles cannot share a slug."""
    title = RoleTitle.objects.create(name="Data Analyst")
    role = Role.objects.create(
        name="Data Analyst", primary_competency_domain=competency_domain
    )
    assert role.alternative_names.get() == title

    with pytest.raises(ValidationError), transaction.atomic():
        Role.objects.create(
            name="Data-Analyst",
            slug="another-role",
            primary_competency_domain=competency_domain,
        )
    assert not Role.objects.filter(name="Data-Analyst").exists()


@pytest.mark.django_db
def test_role_save_does_not_validate_secondary_domains(
    competency_domain: CompetencyDomain,
) -> None:
    """A direct Role save does not validate its existing secondary domains."""
    secondary = CompetencyDomain.objects.create(
        name="Secondary domain", description="Another domain"
    )
    role = Role.objects.create(
        name="Researcher", primary_competency_domain=competency_domain
    )
    role.secondary_competency_domains.add(secondary)
    role.primary_competency_domain = secondary

    role.full_clean()
    role.save()
    role.refresh_from_db()
    assert role.primary_competency_domain == secondary


@pytest.mark.django_db
def test_reverse_secondary_domain_addition_rejects_primary(
    competency_domain: CompetencyDomain,
) -> None:
    """Adding a Role from a domain also rejects its primary domain."""
    role = Role.objects.create(
        name="Researcher", primary_competency_domain=competency_domain
    )

    with pytest.raises(ValidationError, match="must be distinct"):
        with transaction.atomic():
            competency_domain.secondary_roles.add(role)

    assert not role.secondary_competency_domains.exists()


@pytest.mark.django_db
def test_skill_model(
    skill: Skill,
    competency: Competency,
    tool: ToolLanguageMethodology,
    learning_resource: LearningResource,
) -> None:
    """Test the Skill model."""
    assert isinstance(skill, SluggedModel)
    assert skill.name == "Skill"
    assert str(skill) == "Skill (Competency)"
    assert skill.description == "A skill"
    assert skill.slug == "skill"
    assert skill.competency is competency
    assert tool in skill.tools.all()
    assert learning_resource in skill.learning_resources.all()


@pytest.mark.django_db
def test_skill_level_model(skill_level: SkillLevel) -> None:
    """Test the SkillLevel model."""
    assert skill_level.level == 1
    assert skill_level.name == "Beginner"
    assert skill_level.description == "Beginner level"
    assert skill_level.short_description == "Beginner"
    assert skill_level.focus == "Beginner focus"

    # Test validation for unique level
    skill_level = SkillLevel(
        level=1,
        name="Beginner",
        description="Beginner level",
        short_description="Beginner",
        focus="Beginner focus",
    )
    with pytest.raises(
        ValidationError, match=r"Skill level with this Level already exists."
    ):
        skill_level.full_clean()


@pytest.mark.django_db
def test_provider_model(provider: Provider) -> None:
    """Test the Provider model."""
    assert isinstance(provider, SluggedModel)
    assert provider.name == "Provider"
    assert provider.description == "A provider"
    assert provider.url == "https://example.com"
    assert provider.ror == "https://ror.org/12345"


@pytest.mark.django_db
def test_learning_resource_model(
    learning_resource: LearningResource, provider: Provider
) -> None:
    """Test the LearningResource model."""
    assert isinstance(learning_resource, SluggedModel)
    assert learning_resource.name == str(learning_resource) == "Learning Resource"
    assert learning_resource.description == "A learning resource"
    assert learning_resource.slug == "learning-resource"
    assert learning_resource.language == ["en"]
    assert learning_resource.url == "https://example.com/resource"
    assert learning_resource.provider == provider

    learning_resource.language = "invalid-lang"
    with pytest.raises(ValidationError, match=r"invalid-lang"):
        learning_resource.save()


@pytest.mark.django_db
def test_tool_model(
    tool: ToolLanguageMethodology, learning_resource: LearningResource
) -> None:
    """Test the Tool model."""
    assert isinstance(tool, SluggedModel)
    assert tool.name == str(tool) == "Tool"
    assert tool.description == "A tool, methodology, behaviour or language"
    assert tool.slug == "tool"
    assert tool.kind == ToolLanguageMethodology.Kind.TOOL
    assert tool.url == "https://example.com/tool"
    assert learning_resource in tool.learning_resources.all()

    tool.kind = "invalid-kind"
    with pytest.raises(
        ValidationError, match=r"Value 'invalid-kind' is not a valid choice."
    ):
        tool.save()
