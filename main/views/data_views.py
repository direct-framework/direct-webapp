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
        export_format = next(
            (
                available_format()
                for available_format in base_formats.DEFAULT_FORMATS
                if available_format().can_export()
                and str(available_format().get_title()).lower() == format_name
            ),
            None,
        )
        if export_format is None:
            return HttpResponseBadRequest("Unsupported export format.")

        dataset = resource_class().export(model._default_manager.all())
        filename = f"{resource_name}.{export_format.get_extension()}"
        return HttpResponse(
            export_format.export_data(dataset),
            content_type=export_format.get_content_type(),
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )


class FrameworkJSONView(View):
    """A view that downloads the core framework as a JSON file.

    The core framework contains just competency domains, competencies and skills.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Return the nested framework data as an indented JSON attachment.

        Args:
            request: A GET request with no required parameters.

        Returns:
            A JSON response named ``framework.json`` with a ``competency_domains`` list.
            Each domain contains its competencies, and each competency contains its
            skills. Domains, competencies, and skills include their slug, name, and
            description.
        """
        return JsonResponse(
            export_skills_competencies(),
            json_dumps_params=dict(indent=2),
            headers={"Content-Disposition": 'attachment; filename="framework.json"'},
        )


class FrameworkCSVView(View):
    """A view that downloads the core framework as a CSV file.

    The core framework contains only competency domains, competencies and skills.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Define the GET response.

        Args:
            request: A GET request with no required parameters.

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
        framework = export_skills_competencies()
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
