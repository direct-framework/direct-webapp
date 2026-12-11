# Framework data exports

The shared framework datasets are available as public, read-only downloads:

| Dataset | URL |
| --- | --- |
| Core framework | `/api/framework/core/` |
| Competency domains | `/api/framework/competency-domains/` |
| Competencies | `/api/framework/competencies/` |
| Skills | `/api/framework/skills/` |
| Skill levels | `/api/framework/skill-levels/` |
| Providers | `/api/framework/providers/` |
| Learning resources | `/api/framework/learning-resources/` |
| Tools, languages and methodologies | `/api/framework/tools-languages-methodologies/` |

Each URL returns the complete current dataset for that model. JSON is the default;
select another available django-import-export format with `?format=<format>`, for
example `/api/framework/skills/?format=csv`. The response is a named attachment.
Available formats depend on installed optional libraries: CSV, TSV, JSON and HTML
are provided by the declared dependencies, while YAML and spreadsheet formats may
be unavailable.

The exports use the existing import/export resources and their field definitions.
Foreign-key relationships are represented by related slugs, and many-to-many
relationships are represented by pipe-separated slugs rather than JSON arrays.
