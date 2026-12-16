"""Conformance checks C01-C16: core endpoints and run states of a well-behaved run.

Expected behaviour is taken from the WES specification (1.0.0 or 1.1.0, as configured).
"""
from __future__ import annotations

import json

from .client import STATES, TERMINAL, WesClient, unknown_id_like
from .results import FAIL, NA, PASS, SKIP, WARN, Results
from .schemas import validate

CHECKS = {
    "C01": "GET /service-info returns valid ServiceInfo",
    "C02": "service-info advertises the tested workflow type",
    "C03": "GET /runs returns valid RunListResponse",
    "C04": "POST /runs accepts hello-world, returns RunId",
    "C05": "GET /runs/{id}/status returns valid RunStatus",
    "C06": "run reaches a terminal state",
    "C07": "hello-world run ends COMPLETE",
    "C08": "GET /runs/{id} returns valid RunLog",
    "C09": "RunLog reports outputs of the hello-world run",
    "C10": "GET /runs lists the submitted run",
    "C11": "POST /runs/{id}/cancel returns RunId",
    "C12": "cancelled run reaches CANCELED",
    "C13": "unknown run id gives 404",
    "C14": "GET /runs honours page_size",
    "C15": "GET /runs/{id}/tasks returns TaskListResponse (WES 1.1)",
    "C16": "observed states valid, terminal states final",
}


def run(c: WesClient, res: Results) -> None:
    cfg, v = c.cfg, c.cfg["wes_version"]
    check_service_info(c, res)

    r = c.request("GET", "/runs")
    if r.status == 200 and r.obj is not None:
        errors = validate(r.obj, "RunListResponse", v)
        res.record("C03", FAIL if errors else PASS, "; ".join(errors))
    else:
        res.record("C03", FAIL, r.describe())

    # C04: submit hello world
    r = c.submit(cfg["workflows"]["hello"])
    run_id = c.run_id(r)
    if run_id and r.status == 200:
        errors = validate(r.obj, "RunId", v)
        res.record("C04", FAIL if errors else PASS, "; ".join([f"run_id={run_id}"] + errors))
    elif run_id:
        res.record("C04", WARN, f"HTTP {r.status} instead of 200; run_id={run_id}")
    else:
        res.record("C04", FAIL, r.describe(500))

    if run_id:
        check_run(c, res, run_id)
    else:
        for cid in ("C05", "C06", "C07", "C08", "C09", "C10"):
            res.record(cid, SKIP, "no run submitted")
        res.record("C15", SKIP if v == "1.1.0" else NA, "no run submitted")

    check_cancel(c, res)

    # C13: unknown run id
    bogus = unknown_id_like(run_id)
    r = c.request("GET", f"/runs/{bogus}")
    if r.status != 404:
        res.record("C13", FAIL, f"id {bogus}: {r.describe()}")
    elif r.obj is not None and ("msg" in r.obj or "status_code" in r.obj):
        errors = validate(r.obj, "ErrorResponse", v)
        if r.obj.get("status_code") != 404:
            errors.append(f"status_code is {r.obj.get('status_code')!r}, not 404")
        res.record("C13", WARN if errors else PASS, "; ".join(errors))
    else:
        res.record("C13", WARN, f"404 but body is not an ErrorResponse: {r.text[:200]}")

    # C14: paging
    r = c.request("GET", "/runs", params={"page_size": 1})
    runs = r.obj.get("runs") if r.obj else None
    if r.status != 200 or not isinstance(runs, list):
        res.record("C14", FAIL, f"HTTP {r.status}; no 'runs' array in the response")
    elif len(runs) <= 1:
        token = "yes" if r.obj.get("next_page_token") else "no"
        res.record("C14", PASS, f"{len(runs)} run(s), next_page_token={token}")
    else:
        res.record("C14", FAIL, f"page_size=1 returned {len(runs)} runs")

    # C16: every observed state is valid, and nothing leaves a terminal state
    bad = []
    for rid, seen in c.states.items():
        bad += [f"{rid}: invalid state {s}" for s in seen if s not in states(v)]
        bad += [f"{rid}: {a} -> {b}" for a, b in zip(seen, seen[1:]) if a in TERMINAL]
    if not c.states:
        res.record("C16", SKIP, "no states observed")
    else:
        res.record("C16", FAIL if bad else PASS, "; ".join(bad))


def states(version: str) -> tuple:
    """The State enum of a WES version (PREEMPTED was added in 1.1.0)."""
    return STATES if version == "1.1.0" else tuple(s for s in STATES if s != "PREEMPTED")


def check_service_info(c: WesClient, res: Results) -> None:
    """C01, C02."""
    r = c.request("GET", "/service-info")
    if r.status != 200 or r.obj is None:
        res.record("C01", FAIL, r.describe())
        res.record("C02", SKIP, "no service-info")
        return
    errors = validate(r.obj, "ServiceInfo", c.cfg["wes_version"])
    res.record("C01", FAIL if errors else PASS, "; ".join(errors))

    hello = c.cfg["workflows"]["hello"]
    wtype, wversion = hello["workflow_type"], hello["workflow_type_version"]
    advertised = r.obj.get("workflow_type_versions")
    advertised = advertised if isinstance(advertised, dict) else {}
    key = next((k for k in advertised if k.upper() == wtype.upper()), None)
    if key is None:
        res.record("C02", FAIL, f"{wtype} not in workflow_type_versions {list(advertised)[:10]}")
        return
    entry = advertised[key]
    versions = entry.get("workflow_type_version") if isinstance(entry, dict) else None
    versions = [str(x) for x in versions] if isinstance(versions, list) else []
    if wversion in versions:
        res.record("C02", PASS)
    else:
        res.record("C02", WARN, f"type {wtype} listed, but version {wversion} not in {versions}")


def check_run(c: WesClient, res: Results, run_id: str) -> None:
    """C05-C10 and C15 for the submitted hello-world run."""
    cfg, v = c.cfg, c.cfg["wes_version"]

    r, state = c.status(run_id)
    if r.status != 200 or r.obj is None:
        res.record("C05", FAIL, r.describe(300))
    else:
        errors = validate(r.obj, "RunStatus", v)
        if state not in states(v):
            errors.append(f"state {state!r} is not a WES State")
        res.record("C05", FAIL if errors else PASS, "; ".join([f"state={state}"] + errors))

    final = c.wait([run_id], cfg["run_timeout"])[run_id]
    if final in TERMINAL:
        res.record("C06", PASS, f"states seen: {c.history(run_id)}")
        res.record("C07", PASS if final == "COMPLETE" else FAIL, f"final={final}")
    else:
        res.record("C06", FAIL, f"last state {final} after {cfg['run_timeout']}s; seen {c.history(run_id)}")
        res.record("C07", FAIL, f"final={final}")

    # C08, C09: RunLog and outputs
    r = c.request("GET", f"/runs/{run_id}")
    if r.status != 200 or r.obj is None:
        res.record("C08", FAIL, r.describe(300))
        res.record("C09", SKIP, "no RunLog")
    else:
        log = r.obj
        errors = validate(log, "RunLog", v)
        missing = [k for k in ("run_id", "state", "request") if not log.get(k)]
        seen = c.states.get(run_id)
        if seen and log.get("state") and log["state"] != seen[-1]:
            errors.append(f"RunLog.state {log['state']} != status {seen[-1]}")
        if errors:
            res.record("C08", FAIL, "; ".join(errors + ([f"missing/empty {missing}"] if missing else [])))
        else:
            res.record("C08", WARN if missing else PASS, f"missing/empty {missing}" if missing else "")
        outputs = log.get("outputs")
        text = json.dumps(outputs) if outputs is not None else ""
        hint = cfg["expected_output"]
        if outputs in (None, {}, []):
            res.record("C09", FAIL, "outputs empty or missing")
        elif hint.lower() in text.lower():
            res.record("C09", PASS, text[:300])
        else:
            res.record("C09", WARN, f"outputs present but no '{hint}' reference: {text[:300]}")

    # C10: the run is listed (following next_page_token)
    found, token = False, None
    for _ in range(50):
        r = c.request("GET", "/runs", params={"page_token": token} if token else None)
        body = r.obj or {}
        runs = body.get("runs") or []
        if any(isinstance(x, dict) and x.get("run_id") == run_id for x in runs):
            found = True
            break
        token = body.get("next_page_token")
        if not token:
            break
    res.record("C10", PASS if found else FAIL,
               "" if found else "run_id not in GET /runs (or the response is not a RunListResponse)")

    # C15: tasks
    if v != "1.1.0":
        res.record("C15", NA, "endpoint introduced in WES 1.1")
        return
    r = c.request("GET", f"/runs/{run_id}/tasks")
    if r.status == 200 and r.obj is not None:
        errors = validate(r.obj, "TaskListResponse", v)
        res.record("C15", FAIL if errors else PASS, "; ".join(errors))
    else:
        res.record("C15", FAIL, r.describe())


def check_cancel(c: WesClient, res: Results) -> None:
    """C11, C12: cancel the long-running workflow."""
    cfg, v = c.cfg, c.cfg["wes_version"]
    slow = cfg["workflows"].get("slow")
    if not slow:
        res.record("C11", SKIP, "no 'slow' workflow configured")
        res.record("C12", SKIP, "no 'slow' workflow configured")
        return
    r = c.submit(slow)
    run_id = c.run_id(r)
    if not run_id:
        res.record("C11", FAIL, f"could not submit the slow run: {r.describe(300)}")
        res.record("C12", SKIP, "no slow run")
        return
    c.wait([run_id], cfg["cancel_wait_running"], until=TERMINAL | {"RUNNING"})
    r = c.request("POST", f"/runs/{run_id}/cancel")
    if r.status == 200 and r.obj is not None and r.obj.get("run_id"):
        errors = validate(r.obj, "RunId", v)
        res.record("C11", FAIL if errors else PASS, "; ".join(errors))
    else:
        res.record("C11", FAIL, r.describe(300))
    state = c.wait([run_id], cfg["cancel_timeout"])[run_id]
    if state == "CANCELED":
        res.record("C12", PASS, c.history(run_id))
    elif state == "CANCELING":
        res.record("C12", WARN, f"stuck in CANCELING; seen {c.history(run_id)}")
    else:
        res.record("C12", FAIL, f"final={state}; seen {c.history(run_id)}")
