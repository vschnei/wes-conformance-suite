"""Loading and checking the YAML configuration."""
from __future__ import annotations

import os
import pathlib
import re

import yaml

from .schemas import SUPPORTED_VERSIONS

# Optional settings and their defaults (seconds unless stated otherwise).
DEFAULTS = {
    "name": None,                  # label for reports; default: config file name
    "wes_version": "1.1.0",        # WES version the server claims: 1.0.0 or 1.1.0
    "implementation_version": "",  # free text, copied into the report
    "notes": "",                   # free text, copied into the report
    "headers": {},                 # sent with every request, e.g. Authorization; ${VAR} is expanded
    "verify_tls": True,
    "submit_as_json": False,       # POST /runs as JSON instead of multipart/form-data (non-standard)
    "poll_interval": 3,
    "run_timeout": 900,            # hello run must reach a terminal state within this time
    "cancel_wait_running": 120,    # wait for the slow run to be RUNNING before cancelling it
    "cancel_timeout": 180,         # cancelled run must reach CANCELED within this time
    "expected_output": "hello",    # text expected somewhere in RunLog.outputs of the hello run
    "error_run_timeout": 600,      # failing and broken runs must end within this time
    "deferred_timeout": 300,       # invalid requests that were accepted must end within this time
    "cancel_settle": 5,            # wait after cancelling a finished run before re-reading its state
}
NUMBERS = ("poll_interval", "run_timeout", "cancel_wait_running", "cancel_timeout",
           "error_run_timeout", "deferred_timeout", "cancel_settle")
WORKFLOW_ROLES = ("hello", "slow", "failing", "broken")
REQUEST_FIELDS = ("workflow_type", "workflow_type_version", "workflow_url", "workflow_params",
                  "workflow_engine", "workflow_engine_version", "workflow_engine_parameters", "tags")


class ConfigError(Exception):
    pass


def _expand(value: str, where: str) -> str:
    """Replace ${VAR} (only this form) with the environment variable's value."""
    missing = [v for v in re.findall(r"\$\{(\w+)\}", value) if v not in os.environ]
    if missing:
        raise ConfigError(f"{where}: environment variable(s) not set: {', '.join(missing)}")
    return re.sub(r"\$\{(\w+)\}", lambda m: os.environ[m.group(1)], value)


def _workflow(role: str, spec, cfg_dir: pathlib.Path) -> dict:
    if not isinstance(spec, dict):
        raise ConfigError(f"workflows.{role} must be a mapping")
    unknown = set(spec) - set(REQUEST_FIELDS) - {"attachments"}
    if unknown:
        raise ConfigError(f"workflows.{role}: unknown key(s) {sorted(unknown)}")
    for key in ("workflow_type", "workflow_type_version", "workflow_url"):
        if spec.get(key) in (None, ""):
            raise ConfigError(f"workflows.{role}.{key} is required")
    wf = {k: spec[k] for k in REQUEST_FIELDS if spec.get(k) is not None}
    for key in ("workflow_type_version", "workflow_engine_version"):
        if key in wf:
            wf[key] = str(wf[key])
    wf.setdefault("workflow_params", {})
    attachments = []
    items = spec.get("attachments") or []
    if not isinstance(items, list):
        raise ConfigError(f"workflows.{role}.attachments must be a list")
    for item in items:
        item = {"path": item} if isinstance(item, str) else item
        if not isinstance(item, dict) or not item.get("path"):
            raise ConfigError(f"workflows.{role}.attachments: each entry needs a path")
        path = pathlib.Path(os.path.expanduser(item["path"]))
        path = path if path.is_absolute() else (cfg_dir / path).resolve()
        if not path.is_file():
            raise ConfigError(f"workflows.{role}: attachment not found: {path}")
        attachments.append({"path": path, "name": item.get("name", path.name)})
    wf["attachments"] = attachments
    return wf


def load(path) -> dict:
    """Read a config file and return a dict with all defaults filled in."""
    path = pathlib.Path(path)
    try:
        raw = yaml.safe_load(path.read_text()) or {}
    except (OSError, yaml.YAMLError) as e:
        raise ConfigError(f"cannot read {path}: {e}") from e
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: top level must be a mapping")
    unknown = set(raw) - set(DEFAULTS) - {"base_url", "workflows"}
    if unknown:
        raise ConfigError(f"unknown key(s) {sorted(unknown)}")
    if not raw.get("base_url"):
        raise ConfigError("base_url is required, e.g. http://localhost:8080/ga4gh/wes/v1")

    cfg = {**DEFAULTS, **raw}
    cfg["base_url"] = str(cfg["base_url"]).rstrip("/")
    cfg["name"] = cfg["name"] or path.stem
    cfg["wes_version"] = str(cfg["wes_version"])
    if cfg["wes_version"] not in SUPPORTED_VERSIONS:
        raise ConfigError(f"wes_version must be one of {SUPPORTED_VERSIONS}")
    for key in NUMBERS:
        if isinstance(cfg[key], bool) or not isinstance(cfg[key], (int, float)) or cfg[key] < 0:
            raise ConfigError(f"{key} must be a number of seconds")
    headers = cfg["headers"] or {}
    if not isinstance(headers, dict):
        raise ConfigError("headers must be a mapping, e.g. {Authorization: Bearer ...}")
    cfg["headers"] = {str(k): _expand(str(v), f"headers.{k}") for k, v in headers.items()}

    workflows = raw.get("workflows") or {}
    if not isinstance(workflows, dict):
        raise ConfigError("workflows must be a mapping of roles (hello, slow, failing, broken)")
    unknown = set(workflows) - set(WORKFLOW_ROLES)
    if unknown:
        raise ConfigError(f"workflows: unknown role(s) {sorted(unknown)}; use {WORKFLOW_ROLES}")
    if "hello" not in workflows:
        raise ConfigError("workflows.hello is required")
    cfg["workflows"] = {role: _workflow(role, spec, path.parent.resolve()) for role, spec in workflows.items()}
    return cfg
