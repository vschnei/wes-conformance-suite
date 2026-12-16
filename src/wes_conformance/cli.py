"""Command line: `wes-conformance run CONFIG` and `wes-conformance table REPORT...`."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import sys
import traceback

from . import __version__, conformance, errors
from .client import WesClient
from .config import ConfigError, load
from .results import SYMBOLS, Results

SUITES = {"conformance": (conformance, "C"), "errors": (errors, "E")}


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def cmd_run(args) -> int:
    try:
        cfg = load(args.config)
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    suites = list(SUITES) if args.suite == "all" else [args.suite]
    client = WesClient(cfg)
    res = Results({cid: d for s in suites for cid, d in SUITES[s][0].CHECKS.items()}, echo=not args.quiet)
    report = {"tool": "wes-conformance", "tool_version": __version__,
              "target": {k: cfg[k] for k in ("name", "base_url", "wes_version", "implementation_version", "notes")},
              "suites": suites, "started": now(), "details": {}}
    print(f"== {cfg['name']}  {cfg['base_url']}  (WES {cfg['wes_version']})", flush=True)
    crashed = False
    for suite in suites:
        print(f"-- {suite}", flush=True)
        try:
            details = SUITES[suite][0].run(client, res)
            if details:
                report["details"][suite] = details
        except Exception:  # a bug in the suite must not lose the results collected so far
            crashed = True
            report["details"][suite] = {"crash": traceback.format_exc()}
            traceback.print_exc()
    for cid in res.catalog:  # checks a crash prevented
        if cid not in res.outcomes:
            res.record(cid, "SKIP", "not run: the suite crashed")
    report.update(finished=now(), results=res.outcomes,
                  summary={s: res.summary(SUITES[s][1]) for s in suites},
                  observed_states=client.states, http_log=client.log)

    for suite in suites:
        s = report["summary"][suite]
        print(f"{suite}: {s['score']} passed ({s['warn']} warn, {s['fail']} fail, {s['skip']} skipped)")
    out = pathlib.Path(args.out or f"{cfg['name']}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2))
    print(f"report: {out}")
    if crashed:
        return 3
    return 1 if any(o["status"] == "FAIL" for o in res.outcomes.values()) else 0


def cmd_table(args) -> int:
    """Markdown table of several reports, one row per report."""
    reports = [json.loads(pathlib.Path(p).read_text()) for p in args.reports]
    ids = sorted({cid for r in reports for cid in r["results"]})
    suites = sorted({s for r in reports for s in r["summary"]})
    print("| Implementation | WES | " + " | ".join(ids + suites) + " |")
    print("|---|---|" + "---|" * (len(ids) + len(suites)))
    for r in reports:
        cells = [SYMBOLS.get(r["results"].get(cid, {}).get("status"), "") for cid in ids]
        scores = [r["summary"].get(s, {}).get("score", "") for s in suites]
        print(f"| {r['target']['name']} | {r['target']['wes_version']} | " + " | ".join(cells + scores) + " |")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="wes-conformance",
                                 description="Conformance and error-handling tests for GA4GH WES servers.")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="test a WES server described by a config file")
    p.add_argument("config", help="YAML config (see examples/)")
    p.add_argument("--suite", choices=["all", *SUITES], default="all")
    p.add_argument("--out", help="JSON report path (default: <name>.json)")
    p.add_argument("-q", "--quiet", action="store_true", help="print only the summary")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("table", help="print a Markdown table of JSON reports")
    p.add_argument("reports", nargs="+")
    p.set_defaults(func=cmd_table)

    args = ap.parse_args(argv)
    return args.func(args)
