"""Views for getting data from the framework database."""

from __future__ import annotations

import csv
from typing import Any

from django.db.models import Model
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseNotFound,
    JsonResponse,
)
from django.views import View
from import_export import resources
from import_export.formats import base_formats

from ..io_resources import (
    CompetencyDomainResource,
    CompetencyResource,
    LearningResourceResource,
    ProviderResource,
    SkillLevelResource,
    SkillResource,
    ToolLanguageMethodologyResource,
    export_skills_competencies,
)

FRAMEWORK_EXPORTS: dict[str, tuple[type[Model], type[resources.ModelResource[Any]]]] = {
    "competency-domains": (
        CompetencyDomainResource.Meta.model,
        CompetencyDomainResource,
    ),
    "competencies": (CompetencyResource.Meta.model, CompetencyResource),
    "skills": (SkillResource.Meta.model, SkillResource),
    "skill-levels": (SkillLevelResource.Meta.model, SkillLevelResource),
    "providers": (ProviderResource.Meta.model, ProviderResource),
    "learning-resources": (
        LearningResourceResource.Meta.model,
        LearningResourceResource,
    ),
    "tools-languages-methodologies": (
        ToolLanguageMethodologyResource.Meta.model,
        ToolLanguageMethodologyResource,
    ),
}


class FrameworkModelExportView(View):
    """Provide anonymous, read-only exports of explicitly mapped framework models."""

    def get(self, request: HttpRequest, resource_name: str) -> HttpResponse:
        """Return the complete model resource in a requested default format."""
        export_mapping = FRAMEWORK_EXPORTS.get(resource_name)
        if export_mapping is None:
            return HttpResponseNotFound("Unknown framework export.")
        model, resource_class = export_mapping

        format_name = request.GET.get("format", "json")
        available_formats = {
            str(available_format().get_title()).lower(): available_format()
            for available_format in base_formats.DEFAULT_FORMATS
            if available_format().can_export()
        }
        export_format = available_formats.get(format_name)
        if export_format is None:
            return HttpResponseBadRequest(
                "Unsupported export format. Choose one of: "
                + str(list(available_formats.keys())).strip("[]"),
                content_type="text/plain",
            )

        dataset = resource_class().export(model._default_manager.all())
        filename = f"{resource_name}.{export_format.get_extension()}"
        return HttpResponse(
            export_format.export_data(dataset),
            content_type=export_format.get_content_type(),
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )


class FrameworkCoreView(View):
    """A view that downloads the core framework as a JSON or CSV file.

    The core framework contains just competency domains, competencies and skills.
    """

    def _json_response(self, framework: dict[str, Any]) -> HttpResponse:
        """Return the nested core framework as a JSON response.

        Args:
            framework: Dictionary of the nested core framework

        Returns:
            A JSON response named ``framework.json`` with a ``competency_domains`` list.
            Each domain contains its competencies, and each competency contains its
            skills. Domains, competencies, and skills include their slug, name, and
            description.
        """
        return JsonResponse(
            framework,
            json_dumps_params=dict(indent=2),
            headers={"Content-Disposition": 'attachment; filename="framework.json"'},
        )

    def _csv_response(self, framework: dict[str, Any]) -> HttpResponse:
        """Return the nested core framework as a CSV response.

        Args:
            framework: Dictionary of the nested core framework

        Returns:
            An HTTP response containing the full framework as a CSV attachment.
            Columns are as follows:
                - competency_domain
                - competency
                - skill
                - description
                - slug
            For each row that contains a competency domain, rows that follow nest its
            competencies, which then further nest the skills for each competency.
            This is repeated for each competency.
            Description and slug refer to either competency_domain, competency or skill,
            depending on which of these is not empty for any given row.
        """
        response = HttpResponse(
            content_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="framework.csv"'},
        )
        writer = csv.writer(response)
        writer.writerow(
            ["competency_domain", "competency", "skill", "description", "slug"]
        )

        for domain in framework["competency_domains"]:
            writer.writerow(
                [domain["name"], "", "", domain["description"], domain["slug"]]
            )
            for competency in domain["competencies"]:
                writer.writerow(
                    [
                        "",
                        competency["name"],
                        "",
                        competency["description"],
                        competency["slug"],
                    ]
                )
                for skill in competency["skills"]:
                    writer.writerow(
                        [
                            "",
                            "",
                            skill["name"],
                            skill["description"],
                            skill["slug"],
                        ]
                    )

        return response

    def get(self, request: HttpRequest) -> HttpResponse:
        """Return the nested core framework data as a JSON or CSV attachment.

        Args:
            request: A GET request with a parameter `format`, which is either
                'csv' or 'json'. Defaults to 'json' if not provided.

        Returns:
            A JSON response named ``framework.json`` with a ``competency_domains`` list.
            Each domain contains its competencies, and each competency contains its
            skills. Domains, competencies, and skills include their slug, name, and
            description.
        """
        format_name = request.GET.get("format", "json")
        if format_name not in ["json", "csv"]:
            return HttpResponseBadRequest(
                "Unsupported export format. Choose one of: 'csv', 'json'",
                content_type="text/plain",
            )
        framework = export_skills_competencies()

        if format_name == "csv":
            return self._csv_response(framework)
        return self._json_response(framework)
