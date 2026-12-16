"""Check outcomes and their summary."""
from __future__ import annotations

PASS, WARN, FAIL, SKIP, NA = "PASS", "WARN", "FAIL", "SKIP", "NA"
SYMBOLS = {PASS: "✓", WARN: "~", FAIL: "✗", SKIP: "–", NA: "n/a"}


class Results:
    """Collects one outcome per check id and prints each as it is recorded."""

    def __init__(self, catalog: dict[str, str], echo: bool = True):
        self.catalog = catalog      # check id -> description
        self.outcomes: dict[str, dict] = {}
        self.echo = echo

    def record(self, check_id: str, status: str, detail="") -> None:
        detail = str(detail)
        self.outcomes[check_id] = {"check": self.catalog[check_id], "status": status, "detail": detail[:1500]}
        if self.echo:
            line = f"  {check_id} {status:4s} {self.catalog[check_id]}"
            print(line + (f"  -- {detail[:300]}" if detail else ""), flush=True)

    def summary(self, prefix: str) -> dict:
        """Counts for the checks whose id starts with prefix. score = passed / applicable (not NA)."""
        statuses = [o["status"] for cid, o in self.outcomes.items() if cid.startswith(prefix)]
        counts = {s: statuses.count(s) for s in (PASS, WARN, FAIL, SKIP, NA)}
        applicable = len(statuses) - counts[NA]
        return {"passed": counts[PASS], "applicable": applicable,
                "score": f"{counts[PASS]}/{applicable}", **{k.lower(): v for k, v in counts.items()}}
