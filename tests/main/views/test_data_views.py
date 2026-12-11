"""Test suite for the data views.

This test module includes tests for data views of the app.
"""

import csv
from http import HTTPStatus
from io import StringIO

import pytest
from django.urls import reverse
from import_export.formats import base_formats


class TestFrameworkJSONView:
    """Test suite for the framework JSON download view."""

    def _get_url(self):
        return f"{reverse('framework-core-export')}?format=json"

    def test_get_downloads_framework_json(self, mocker, client):
        """Test the GET returns the framework JSON as a named attachment."""
        framework_dict = {"competency_domains": []}
        export_mock = mocker.patch(
            "main.views.data_views.export_skills_competencies",
            return_value=framework_dict,
        )

        response = client.get(self._get_url())

        assert response.status_code == HTTPStatus.OK
        assert response["Content-Disposition"] == (
            'attachment; filename="framework.json"'
        )
        export_mock.assert_called_once()
        assert response.json() == framework_dict

    def test_only_get_is_allowed(self, client):
        """Test that the JSON download view only allows GET requests."""
        response = client.post(self._get_url())
        assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED
        response = client.put(self._get_url())
        assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED
        response = client.patch(self._get_url())
        assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED
        response = client.delete(self._get_url())
        assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED
        response = client.trace(self._get_url())
        assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED


class TestFrameworkCSVView:
    """Test suite for the framework CSV download view."""

    def _get_url(self):
        return f"{reverse('framework-core-export')}?format=csv"

    def test_get_downloads_nested_framework_csv(self, mocker, client):
        """Test the CSV download flattens domains, competencies, and skills."""
        framework_data = {
            "competency_domains": [
                {
                    "name": "Domain",
                    "description": "Domain description",
                    "slug": "domain",
                    "competencies": [
                        {
                            "name": "Competency",
                            "description": "Competency description",
                            "slug": "competency",
                            "skills": [
                                {
                                    "name": "Skill",
                                    "description": "Skill description",
                                    "slug": "skill",
                                }
                            ],
                        }
                    ],
                }
            ]
        }
        export_mock = mocker.patch(
            "main.views.data_views.export_skills_competencies",
            return_value=framework_data,
        )

        response = client.get(self._get_url())

        assert response.status_code == HTTPStatus.OK
        assert response["Content-Type"] == "text/csv"
        assert response["Content-Disposition"] == (
            'attachment; filename="framework.csv"'
        )
        export_mock.assert_called_once()
        rows = list(csv.reader(StringIO(response.content.decode())))
        assert rows == [
            ["competency_domain", "competency", "skill", "description", "slug"],
            ["Domain", "", "", "Domain description", "domain"],
            ["", "Competency", "", "Competency description", "competency"],
            ["", "", "Skill", "Skill description", "skill"],
        ]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("resource_name", "fixture_name", "identifier_field"),
    [
        ("competency-domains", "competency_domain", "slug"),
        ("competencies", "competency", "slug"),
        ("skills", "skill", "slug"),
        ("skill-levels", "skill_level", "level"),
        ("providers", "provider", "slug"),
        ("learning-resources", "learning_resource", "slug"),
        ("tools-languages-methodologies", "tool", "slug"),
    ],
)
def test_framework_model_export_is_public_and_complete(
    client, request, resource_name, fixture_name, identifier_field
):
    """Export a complete framework resource anonymously as a named JSON file."""
    record = request.getfixturevalue(fixture_name)

    response = client.get(f"/api/framework/{resource_name}/")

    assert response.status_code == HTTPStatus.OK
    assert response["Content-Type"] == "application/json"
    assert response["Content-Disposition"] == (
        f'attachment; filename="{resource_name}.json"'
    )
    records = response.json()
    assert len(records) == 1
    assert records[0][identifier_field] == str(getattr(record, identifier_field))
    assert records[0]["name"] == record.name


@pytest.mark.django_db
def test_skill_export_keeps_existing_relationship_encoding(client, skill):
    """Keep foreign keys and many-to-many relationships in the resource format."""
    response = client.get("/api/framework/skills/")

    assert response.status_code == HTTPStatus.OK
    exported_skill = response.json()[0]
    assert exported_skill["competency"] == skill.competency.slug
    assert exported_skill["tools_languages_methodologies"] == "tool"
    assert exported_skill["learning_resources"] == "learning-resource"
    assert exported_skill["related_skills"] == ""


@pytest.mark.django_db
def test_framework_model_export_includes_every_record(client, provider):
    """Return all records instead of limiting the export to one result."""
    from main.models import Provider

    second_provider = Provider.objects.create(
        name="Second Provider",
        description="Another provider",
    )

    response = client.get("/api/framework/providers/")

    assert response.status_code == HTTPStatus.OK
    assert {record["slug"] for record in response.json()} == {
        provider.slug,
        second_provider.slug,
    }


@pytest.mark.parametrize("file_format", base_formats.DEFAULT_FORMATS)
@pytest.mark.django_db
def test_framework_model_export_supports_available_default_formats(
    client, file_format, provider
):
    """Serve every currently available export-capable default format."""
    if not file_format().can_export():
        pytest.skip(f"{file_format.__name__} cannot export")

    extension = file_format().get_extension()
    format_name = str(file_format().get_title())
    response = client.get(f"/api/framework/providers/?format={format_name}")

    assert response.status_code == HTTPStatus.OK
    assert response["Content-Type"] == file_format().get_content_type()
    assert response["Content-Disposition"] == (
        f'attachment; filename="providers.{extension}"'
    )
    if file_format().is_binary():
        assert response.content
    else:
        assert b"Provider" in response.content


@pytest.mark.django_db
def test_framework_model_export_defaults_to_json(client):
    """Use the machine-readable JSON representation when format is omitted."""
    response = client.get("/api/framework/providers/")

    assert response.status_code == HTTPStatus.OK
    assert response["Content-Type"] == "application/json"
    assert response["Content-Disposition"] == ('attachment; filename="providers.json"')


@pytest.mark.parametrize("query", ["?format=unknown", "?format="])
def test_framework_model_export_rejects_unknown_formats(client, query):
    """Report unsupported format requests as client errors."""
    response = client.get(f"/api/framework/providers/{query}")

    assert response.status_code == HTTPStatus.BAD_REQUEST


def test_framework_model_export_rejects_unavailable_default_format(client, monkeypatch):
    """Do not serve formats absent from django-import-export's available defaults."""
    monkeypatch.setattr(base_formats, "DEFAULT_FORMATS", [])

    response = client.get("/api/framework/providers/?format=json")

    assert response.status_code == HTTPStatus.BAD_REQUEST


@pytest.mark.django_db
def test_framework_model_export_returns_empty_dataset(client):
    """Return an empty export when a model has no records."""
    response = client.get("/api/framework/competency-domains/")

    assert response.status_code == HTTPStatus.OK
    assert response.json() == []


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_framework_model_export_is_read_only(client, method):
    """Reject write methods on the public export endpoint."""
    response = getattr(client, method)("/api/framework/providers/")

    assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED


def test_framework_model_export_returns_404_for_unknown_resource(client):
    """Do not expose resources without an explicit export mapping."""
    response = client.get("/api/framework/skill-profiles/")

    assert response.status_code == HTTPStatus.NOT_FOUND


def test_every_concrete_framework_model_has_an_explicit_export_mapping():
    """Require each concrete shared framework model to have an export resource."""
    from django.db.models import Model

    from main import views
    from main.models import framework_models

    concrete_framework_models = {
        model
        for model in vars(framework_models).values()
        if isinstance(model, type)
        and issubclass(model, Model)
        and model.__module__ == framework_models.__name__
        and not model._meta.abstract
    }
    mapped_models = {
        model for model, _resource in getattr(views, "FRAMEWORK_EXPORTS", {}).values()
    }

    assert mapped_models == concrete_framework_models
