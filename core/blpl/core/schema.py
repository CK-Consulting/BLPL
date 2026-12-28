"""JSON Schema loader and validator for pipeline stage inputs and outputs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

# schemas/ lives at the repo root: blpl/core/schema.py → blpl/ → repo/.
_SCHEMAS_DIR = Path(__file__).resolve().parents[2] / "schemas"

_SCHEMA_FILES = {
    "design_artifact": "design_artifact.v1.json",
    "bom": "bom.v1.json",
    "coverage_report": "coverage_report.v1.json",
    "nets": "nets.v1.json",
    "gaps": "gaps.v1.json",
    "project_config": "project_config.v1.json",
    "rules_review": "rules_review.v1.json",
    "rules_panel": "rules_panel.v1.json",
    "part_provenance": "part_provenance.v1.json",
}


def _load(name: str) -> dict[str, Any]:
    path = _SCHEMAS_DIR / _SCHEMA_FILES[name]
    with path.open() as f:
        return json.load(f)


def settings_help(name: str = "project_config") -> dict[str, dict[str, str]]:
    """User-facing label, help and hint for each setting of a schema, by path.

    The schema's own descriptions are written for whoever maintains the
    pipeline: they cite modules and past bugs. A form built from the schema
    needs a name, a sentence and a hint for whoever is designing a board, and
    those live beside the schema in ``<name>.help.v1.json``. ``setting_paths``
    says which paths that file must cover.
    """
    path = _SCHEMAS_DIR / _SCHEMA_FILES[name].replace(".v1.json", ".help.v1.json")
    with path.open(encoding="utf-8") as f:
        return json.load(f)["settings"]


def setting_paths(name: str = "project_config") -> list[str]:
    """Every property a schema declares, as the paths ``settings_help`` uses.

    ``a.b`` is a key, ``a[]`` an item of a list, ``a.*`` any key of a map, and
    ``$d.b`` a key of ``$defs/d``: a definition is walked once, under its own
    name, and not again at each place that refers to it.
    """
    schema = _load(name)
    out: list[str] = []

    def walk(node: Any, path: str) -> None:
        if not isinstance(node, dict):
            return
        for key, sub in (node.get("properties") or {}).items():
            here = f"{path}.{key}" if path else key
            out.append(here)
            walk(sub, here)
        if isinstance(node.get("items"), dict):
            walk(node["items"], path + "[]")
        if isinstance(node.get("additionalProperties"), dict):
            walk(node["additionalProperties"], path + ".*")
        for branch in (*(node.get("oneOf") or []), *(node.get("anyOf") or [])):
            walk(branch, path)

    walk(schema, "")
    for d, sub in (schema.get("$defs") or {}).items():
        walk(sub, "$" + d)
    return out


def validator(name: str) -> Draft202012Validator:
    """Return a Draft 2020-12 validator for the named schema.

    Raises KeyError if the schema name is unknown.
    """
    return Draft202012Validator(_load(name))


def validate(name: str, data: Any) -> None:
    """Validate data against the named schema. Raises ValidationError on failure."""
    validator(name).validate(data)


def load_json(path: Path) -> Any:
    with Path(path).open() as f:
        return json.load(f)


def dump_json(path: Path, data: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as f:
        json.dump(data, f, indent=2, sort_keys=False)
        f.write("\n")
