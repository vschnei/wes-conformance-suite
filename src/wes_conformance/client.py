"""A small WES client that records every exchange and every observed run state."""
from __future__ import annotations

import json
import random
import string
import time
import uuid
from dataclasses import dataclass

import requests

STATES = ("UNKNOWN", "QUEUED", "INITIALIZING", "RUNNING", "PAUSED", "COMPLETE",
          "EXECUTOR_ERROR", "SYSTEM_ERROR", "CANCELED", "CANCELING", "PREEMPTED")
TERMINAL = frozenset({"COMPLETE", "EXECUTOR_ERROR", "SYSTEM_ERROR", "CANCELED", "PREEMPTED"})
ERROR_STATES = frozenset({"EXECUTOR_ERROR", "SYSTEM_ERROR"})


@dataclass
class Reply:
    """An HTTP response, or a connection error (status None). Never raises."""
    status: int | None
    text: str = ""
    error: str = ""
    obj: dict | None = None     # the body if it is a JSON object

    def describe(self, n: int = 200) -> str:
        if self.status is None:
            return f"connection error: {self.error}"
        return f"HTTP {self.status}" + (f": {self.text[:n]}" if self.text else "")


class WesClient:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.base = cfg["base_url"]
        self.verify = cfg["verify_tls"]
        self.session = requests.Session()
        self.session.headers.update(cfg["headers"])
        self.log: list[dict] = []           # every request (headers are never recorded)
        self.states: dict[str, list] = {}   # run_id -> states seen, consecutive duplicates removed

    # ------------------------------------------------------------------ HTTP
    def request(self, method: str, path: str, *, auth: bool = True, note: str = "",
                external: bool = False, **kw) -> Reply:
        """`path` is relative to base_url, or an absolute http(s) URL. auth=False omits the headers.
        external=True marks a request that is not a WES API call (e.g. fetching a log file)."""
        url = path if path.startswith(("http://", "https://")) else self.base + path
        kw.setdefault("timeout", 60)
        entry = {"method": method, "url": url + (f" {note}" if note else "")}
        if external:
            entry["external"] = True
        t0 = time.time()
        try:
            send = self.session.request if auth else requests.request
            r = send(method, url, verify=self.verify, **kw)
        except requests.RequestException as e:
            self.log.append({**entry, "error": str(e)})
            return Reply(None, error=str(e))
        try:
            body = r.json()
        except ValueError:
            body = None
        # keep error bodies whole (E16 checks them); shorten others
        limit = 100_000 if r.status_code >= 400 else 4000
        self.log.append({**entry, "status": r.status_code, "ms": int((time.time() - t0) * 1000),
                         "body": r.text[:limit]})
        return Reply(r.status_code, r.text, obj=body if isinstance(body, dict) else None)

    # ------------------------------------------------------------------ runs
    def submit(self, wf: dict, mutate=None, empty: bool = False) -> Reply:
        """POST /runs. `mutate(fields)` may edit the request fields in place; empty=True sends no fields."""
        fields = {} if empty else {k: v for k, v in wf.items() if k != "attachments"}
        if mutate:
            mutate(fields)
        if self.cfg["submit_as_json"]:
            return self.request("POST", "/runs", json=fields)
        if empty:  # a multipart body with no parts
            boundary = uuid.uuid4().hex
            return self.request("POST", "/runs", data=f"--{boundary}--\r\n".encode(),
                                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        parts = [(k, (None, v if isinstance(v, str) else json.dumps(v))) for k, v in fields.items()]
        parts += [("workflow_attachment", (a["name"], a["path"].read_bytes())) for a in wf["attachments"]]
        return self.request("POST", "/runs", files=parts)

    @staticmethod
    def run_id(reply: Reply) -> str | None:
        """The run_id of a successful submission, else None."""
        if reply.status is not None and 200 <= reply.status < 300 and reply.obj and reply.obj.get("run_id"):
            return str(reply.obj["run_id"])
        return None

    def status(self, run_id: str) -> tuple[Reply, str | None]:
        reply = self.request("GET", f"/runs/{run_id}/status")
        state = reply.obj.get("state") if reply.obj else None
        if state is not None:
            state = state if isinstance(state, str) else json.dumps(state)
            seen = self.states.setdefault(run_id, [])
            if not seen or seen[-1] != state:
                seen.append(state)
        return reply, state

    def wait(self, run_ids, timeout: float, until=TERMINAL) -> dict:
        """Poll until every run is in `until` or the timeout passes. Returns {run_id: last state}."""
        last = {i: None for i in run_ids}
        pending = set(run_ids)
        deadline = time.time() + timeout
        while pending and time.time() < deadline:
            for i in sorted(pending):
                _, last[i] = self.status(i)
                if last[i] in until:
                    pending.discard(i)
            if pending:
                time.sleep(float(self.cfg["poll_interval"]))
        return last

    def history(self, run_id: str) -> str:
        return " -> ".join(self.states.get(run_id, []))


def unknown_id_like(issued: str | None) -> str:
    """A random run id in the same format as one the server issued, so that a server cannot
    reject it for its format alone. A random UUID if no id was issued."""
    if not issued:
        return str(uuid.uuid4())
    try:
        uuid.UUID(issued)
        if len(issued) in (32, 36):
            new = str(uuid.uuid4())
            return new if len(issued) == 36 else new.replace("-", "")
    except ValueError:
        pass
    rnd = random.SystemRandom()
    alnum = [c for c in issued if c.isalnum()]
    is_hex = bool(alnum) and all(c in string.hexdigits for c in alnum) and not all(c.isdigit() for c in alnum)
    out = []
    for c in issued:
        if is_hex and c in "0123456789abcdef":
            out.append(rnd.choice("0123456789abcdef"))
        elif is_hex and c in "ABCDEF":
            out.append(rnd.choice("0123456789ABCDEF"))
        elif c.isdigit():
            out.append(rnd.choice(string.digits))
        elif c.islower():
            out.append(rnd.choice(string.ascii_lowercase))
        elif c.isupper():
            out.append(rnd.choice(string.ascii_uppercase))
        else:
            out.append(c)
    new = "".join(out)
    return new if new != issued else str(uuid.uuid4())
