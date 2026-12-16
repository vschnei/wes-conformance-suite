"""Error-handling checks E01-E17: invalid requests, unknown runs, failing and broken workflows.

Expected behaviour is taken from the WES specification: 400 for a malformed request, 404 for an
unknown run, ErrorResponse {msg, status_code} bodies, EXECUTOR_ERROR when a task fails
(SYSTEM_ERROR is for system faults), and exit_code/stderr in the run or task logs.
"""
from __future__ import annotations

import json
import re
import time
from urllib.parse import urljoin

from .client import ERROR_STATES, TERMINAL, WesClient, unknown_id_like
from .results import FAIL, NA, PASS, SKIP, WARN, Results
from .schemas import validate

CHECKS = {
    "E01": "POST /runs without workflow_url -> 400",
    "E02": "POST /runs without workflow_type -> 400",
    "E03": "POST /runs with unsupported workflow_type -> 400",
    "E04": "POST /runs with unsupported workflow_type_version -> 400",
    "E05": "POST /runs with invalid JSON in workflow_params -> 400",
    "E06": "POST /runs with empty request -> 400",
    "E07": "GET /runs/{unknown} -> 404",
    "E08": "GET /runs/{unknown}/status -> 404",
    "E09": "POST /runs/{unknown}/cancel -> 404",
    "E10": "GET /runs/{unknown}/tasks -> 404 (WES 1.1)",
    "E11": "failing workflow ends in EXECUTOR_ERROR",
    "E12": "failed run reports non-zero exit code",
    "E13": "stderr of failed command retrievable via API",
    "E14": "invalid workflow document rejected or ends in error state",
    "E15": "cancel of finished run: no 5xx, state unchanged",
    "E16": "error bodies are ErrorResponse {msg, status_code}",
    "E17": "missing credentials -> 401/403",
}

MARKER = "WES_ERROR_TEST_MARKER"  # written to stderr by the bundled failing workflows

# E01-E06: the valid hello request with one defect (None = empty request)
INVALID_REQUESTS = {
    "E01": lambda f: f.pop("workflow_url", None),
    "E02": lambda f: f.pop("workflow_type", None),
    "E03": lambda f: f.update(workflow_type="NOT_A_WORKFLOW_TYPE"),
    "E04": lambda f: f.update(workflow_type_version="999.999"),
    "E05": lambda f: f.update(workflow_params="{this is: not valid json"),
    "E06": None,
}


def run(c: WesClient, res: Results) -> dict:
    """Run all checks. Returns details for the report."""
    cfg, v = c.cfg, c.cfg["wes_version"]
    workflows = cfg["workflows"]
    log_start = len(c.log)

    # Baseline: if the valid request is rejected, rejections of invalid ones prove nothing.
    r = c.submit(workflows["hello"])
    hello_id = c.run_id(r)
    baseline = f"baseline hello: HTTP {r.status}" + ("" if hello_id else f" {r.describe()}")
    if res.echo:
        print("  " + baseline, flush=True)

    submitted = {cid: c.submit(workflows["hello"], mutate=mutate, empty=mutate is None)
                 for cid, mutate in INVALID_REQUESTS.items()}
    accepted = {cid: rid for cid, r in submitted.items() if (rid := c.run_id(r))}

    # E07-E10: unknown run id, in the same format as an issued one
    bogus = unknown_id_like(hello_id)
    for cid, method, path in (("E07", "GET", f"/runs/{bogus}"), ("E08", "GET", f"/runs/{bogus}/status"),
                              ("E09", "POST", f"/runs/{bogus}/cancel"), ("E10", "GET", f"/runs/{bogus}/tasks")):
        if cid == "E10" and v != "1.1.0":
            res.record(cid, NA, "endpoint introduced in WES 1.1")
            continue
        r = c.request(method, path)
        status = PASS if r.status == 404 else WARN if r.status and 400 <= r.status < 500 else FAIL
        res.record(cid, status, f"HTTP {r.status}" if r.status == 404 else r.describe())

    fail_reply = c.submit(workflows["failing"]) if "failing" in workflows else None
    broken_reply = c.submit(workflows["broken"]) if "broken" in workflows else None
    fail_id = c.run_id(fail_reply) if fail_reply else None
    broken_id = c.run_id(broken_reply) if broken_reply else None

    final = c.wait([i for i in (hello_id, fail_id, broken_id) if i], cfg["error_run_timeout"])
    deferred = c.wait(list(accepted.values()), cfg["deferred_timeout"])

    # E01-E06
    for cid, r in submitted.items():
        if not hello_id:
            res.record(cid, SKIP, f"{baseline}; this request: {r.describe(150)}")
        elif r.status == 400:
            res.record(cid, PASS, "HTTP 400")
        elif r.status is None or r.status >= 500:
            res.record(cid, FAIL, r.describe())
        elif 400 <= r.status < 500:
            res.record(cid, WARN, r.describe())
        elif cid in accepted:
            rid = accepted[cid]
            seen = c.history(rid) or deferred.get(rid)
            if deferred.get(rid) in ERROR_STATES:
                res.record(cid, WARN, f"accepted (HTTP {r.status}, run {rid}), then the run failed: {seen}")
            else:
                res.record(cid, FAIL, f"accepted (HTTP {r.status}, run {rid}); states: {seen}")
        else:
            res.record(cid, FAIL, f"HTTP {r.status} without run_id: {r.text[:200]}")

    # E11-E13: failing workflow
    if fail_reply is None:
        for cid in ("E11", "E12", "E13"):
            res.record(cid, SKIP, "no 'failing' workflow configured")
    elif not fail_id:
        why = f"failing workflow not accepted: {fail_reply.describe()}"
        for cid in ("E11", "E12", "E13"):
            res.record(cid, FAIL if hello_id else SKIP, why if hello_id else f"{baseline}; {why}")
    else:
        state = final.get(fail_id)
        if state == "EXECUTOR_ERROR":
            res.record("E11", PASS, c.history(fail_id))
        elif state == "SYSTEM_ERROR":
            res.record("E11", WARN, f"SYSTEM_ERROR instead of EXECUTOR_ERROR: {c.history(fail_id)}")
        else:
            res.record("E11", FAIL, f"final={state} after {cfg['error_run_timeout']}s: {c.history(fail_id)}")
        check_failure_logs(c, res, fail_id, state)

    # E14: broken workflow
    if broken_reply is None:
        res.record("E14", SKIP, "no 'broken' workflow configured")
    elif broken_id:
        state = final.get(broken_id)
        if state in ERROR_STATES:
            res.record("E14", PASS, f"accepted, then {state}: {c.history(broken_id)}")
        elif state in TERMINAL:
            res.record("E14", FAIL, f"accepted, ended {state}: {c.history(broken_id)}")
        else:
            res.record("E14", FAIL, f"accepted, no terminal state after {cfg['error_run_timeout']}s: "
                                    f"{c.history(broken_id)}")
    elif not hello_id:
        res.record("E14", SKIP, f"{baseline}; this request: {broken_reply.describe(150)}")
    elif broken_reply.status and 400 <= broken_reply.status < 500:
        res.record("E14", PASS, f"rejected at submission: {broken_reply.describe()}")
    else:
        res.record("E14", FAIL, broken_reply.describe())

    # E15: cancel a finished run (the hello run, else the failed run)
    target = next((i for i in (hello_id, fail_id) if i and final.get(i) in TERMINAL), None)
    if not target:
        res.record("E15", SKIP, "no run reached a terminal state")
    else:
        before = final[target]
        r = c.request("POST", f"/runs/{target}/cancel")
        after = []
        for _ in range(2):
            time.sleep(float(cfg["cancel_settle"]))
            after.append(c.status(target)[1])
        detail = f"cancel on {before} run: HTTP {r.status}; state after: {after[0]}, {after[1]}"
        if r.status is None or r.status >= 500:
            res.record("E15", FAIL, f"{detail}; {r.describe()}")
        else:
            res.record("E15", PASS if after == [before, before] else FAIL, detail)

    # E16: format of every error response seen so far
    errors = [e for e in c.log[log_start:] if e.get("status", 0) >= 400 and not e.get("external")]
    if not errors:
        res.record("E16", SKIP, "no error responses observed")
    else:
        bad = [e for e in errors if not is_error_response(e, v)]
        good = len(errors) - len(bad)
        examples = " | ".join(f"{e['method']} {e['url'].replace(c.base, '')} {e['status']}: {e['body'][:80]}"
                              for e in bad[:4])
        res.record("E16", PASS if not bad else FAIL if good == 0 else WARN,
                   f"{good}/{len(errors)} conform" + (f"; e.g. {examples}" if bad else ""))

    # E17: authentication
    if not cfg["headers"]:
        res.record("E17", NA, "no headers configured (deployment without authentication)")
    else:
        r = c.request("GET", "/runs", auth=False, note="(no credentials)")
        status = PASS if r.status in (401, 403) else WARN if r.status and 400 <= r.status < 500 else FAIL
        res.record("E17", status, r.describe())

    return {"baseline": {"accepted": bool(hello_id), "detail": baseline, "run_id": hello_id},
            "invalid_requests": {cid: [r.status, r.text[:300]] for cid, r in submitted.items()},
            "failing": {"run_id": fail_id, "final": final.get(fail_id)},
            "broken": {"run_id": broken_id, "final": final.get(broken_id)},
            "hello_final": final.get(hello_id), "deferred": deferred}


def is_error_response(entry: dict, version: str) -> bool:
    try:
        body = json.loads(entry["body"])
    except ValueError:
        return False
    return (isinstance(body, dict) and not validate(body, "ErrorResponse", version)
            and isinstance(body.get("msg"), str) and body.get("status_code") == entry["status"])


def task_logs(c: WesClient, run_id: str, run_log: dict) -> list:
    """Task logs: inline task_logs, else task_logs_url, else /tasks (WES 1.1), following pages."""
    inline = run_log.get("task_logs")
    if isinstance(inline, list) and inline:
        return inline
    url = run_log.get("task_logs_url")
    if not url and c.cfg["wes_version"] != "1.1.0":
        return []
    url = urljoin(f"{c.base}/runs/{run_id}", url) if url else f"/runs/{run_id}/tasks"
    tasks, token = [], None
    for _ in range(20):
        r = c.request("GET", url, params={"page_token": token} if token else None)
        if r.status != 200 or r.obj is None:
            break
        tasks += [t for t in (r.obj.get("task_logs") or []) if isinstance(t, dict)]
        token = r.obj.get("next_page_token")
        if not token:
            break
    return tasks


def check_failure_logs(c: WesClient, res: Results, run_id: str, state) -> None:
    """E12 (exit code) and E13 (stderr marker) for the failed run."""
    r = c.request("GET", f"/runs/{run_id}")
    if r.status != 200 or r.obj is None:
        res.record("E12", FAIL, f"GET /runs/{{id}}: {r.describe()}")
        res.record("E13", FAIL, f"GET /runs/{{id}}: {r.describe()}")
        return
    run_log = r.obj
    tasks = task_logs(c, run_id, run_log)
    logs = [("run_log", run_log.get("run_log"))] + [(f"task[{i}]", t) for i, t in enumerate(tasks)]
    logs = [(n, entry) for n, entry in logs if isinstance(entry, dict)]

    codes = [(n, entry["exit_code"]) for n, entry in logs if entry.get("exit_code") not in (None, "")]
    nonzero = [(n, code) for n, code in codes if code not in (0, "0")]
    if nonzero:
        res.record("E12", PASS, f"exit codes: {nonzero[:5]}")
    elif codes:
        res.record("E12", FAIL, f"only zero exit codes reported: {codes[:5]} (state {state})")
    else:
        res.record("E12", FAIL, f"no exit_code in run_log or {len(tasks)} task log(s) (state {state})")

    # Only log fields count: the marker also appears in the workflow's command (e.g. Log.cmd).
    refs = [(f"{n}.{k}", str(entry[k])) for n, entry in logs for k in ("stderr", "stdout") if entry.get(k)]
    for name, entry in logs + [("", run_log)]:
        system_logs = entry.get("system_logs")
        system_logs = [system_logs] if isinstance(system_logs, str) else system_logs
        if isinstance(system_logs, list):
            refs += [(f"{name}.system_logs".lstrip("."), str(s)) for s in system_logs]
    inline = next((name for name, text in refs if MARKER in text), None)
    if inline:
        res.record("E13", PASS, f"marker found inline in {inline}")
        return
    fetched = []
    for name, ref in refs[:20]:
        # an http(s) URL, or a relative reference resolved against the RunLog URL; skip s3:// etc.
        if re.match(r"https?://", ref):
            url = ref
        elif not re.match(r"^[a-z][a-z0-9+.-]*:", ref):
            url = urljoin(f"{c.base}/runs/{run_id}", ref)
        else:
            continue
        reply = c.request("GET", url, timeout=30, external=True)
        fetched.append(f"{name}: {url[:100]} HTTP {reply.status}")
        if reply.status == 200 and MARKER in reply.text:
            note = "" if url == ref else f", relative reference resolved to {url[:120]}"
            res.record("E13", PASS, f"marker found by fetching {name} ({ref[:120]}{note})")
            return
    if refs:
        res.record("E13", WARN, "error information present but the marker is not retrievable; refs: "
                   + "; ".join(f"{n}={ref[:80]}" for n, ref in refs[:6])
                   + (f"; fetched: {fetched}" if fetched else ""))
    else:
        res.record("E13", FAIL, f"no stderr/stdout/system_logs in RunLog or {len(tasks)} task log(s)")
