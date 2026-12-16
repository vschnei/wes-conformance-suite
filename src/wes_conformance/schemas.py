"""Validation against the JSON schemas of the official WES OpenAPI documents."""
from __future__ import annotations

import functools
import json
from importlib import resources

import jsonschema
import yaml

SUPPORTED_VERSIONS = ("1.0.0", "1.1.0")
_SERVICE_REF = ("https://raw.githubusercontent.com/ga4gh-discovery/ga4gh-service-info/"
                "v1.0.0/service-info.yaml#/components/schemas/Service")


def _read(name: str) -> dict:
    return yaml.safe_load(resources.files(__package__).joinpath("schemas", name).read_text())


def _to_jsonschema(node):
    """OpenAPI 3.0 -> JSON Schema: 'nullable' becomes a type list, OpenAPI-only keys are dropped."""
    if isinstance(node, dict):
        node = {k: _to_jsonschema(v) for k, v in node.items()
                if k not in ("example", "discriminator", "xml", "externalDocs")}
        if node.pop("nullable", False) and "type" in node:
            node["type"] = [node["type"], "null"]
        return node
    if isinstance(node, list):
        return [_to_jsonschema(x) for x in node]
    return node


@functools.lru_cache(maxsize=None)
def _root(version: str) -> tuple[dict, str]:
    """Return (schema document, $ref prefix) for a WES version."""
    if version == "1.0.0":
        return _to_jsonschema({"definitions": _read("wes_1.0.0.yaml")["definitions"]}), "#/definitions/"
    if version == "1.1.0":
        defs = _read("wes_1.1.0.yaml")["components"]["schemas"]
        # The 1.1.0 ServiceInfo refers to the external GA4GH service-info schema: inline it.
        defs = json.loads(json.dumps(defs).replace(_SERVICE_REF, "#/components/schemas/GA4GHService"))
        service_info = _read("service-info_1.0.0.yaml")["components"]["schemas"]
        defs["GA4GHService"] = service_info["Service"]
        defs["ServiceType"] = service_info["ServiceType"]
        return _to_jsonschema({"components": {"schemas": defs}}), "#/components/schemas/"
    raise ValueError(f"unsupported WES version {version!r}; use one of {SUPPORTED_VERSIONS}")


def validate(obj, name: str, version: str) -> list[str]:
    """Validate obj against schema `name` (e.g. "RunLog"). Returns error messages; empty means valid."""
    root, prefix = _root(version)
    validator = jsonschema.Draft4Validator({**root, "$ref": prefix + name})
    errors = sorted(validator.iter_errors(obj), key=lambda e: list(e.absolute_path))
    return [f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message[:200]}" for e in errors[:8]]
