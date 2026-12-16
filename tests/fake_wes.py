"""A minimal in-memory WES server used to test the suite itself. It does not run workflows: the
outcome of a run is chosen by the name of its workflow_url (hello, sleep, fail, broken).

FakeWes() follows the WES 1.1.0 specification; FakeWes(sloppy=True) has typical defects.
quirks: "cmd_only" (the failed run reports its command but no stderr), "odd_types" (unexpected
JSON types: integer run ids, a list as state, null workflow_type_version).
"""
from __future__ import annotations

import email
import email.policy
import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PREFIX = "/ga4gh/wes/v1"
MARKER = "WES_ERROR_TEST_MARKER"


def parse_multipart(body: bytes, content_type: str) -> tuple[dict, list]:
    msg = email.message_from_bytes(b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + body,
                                   policy=email.policy.HTTP)
    fields, files = {}, []
    if msg.is_multipart():
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            data = part.get_payload(decode=True) or b""
            if part.get_filename():
                files.append((part.get_filename(), data))
            else:
                fields[name] = data.decode()
    return fields, files


class FakeWes:
    def __init__(self, token: str | None = None, sloppy: bool = False, quirks=()):
        self.token, self.sloppy, self.quirks = token, sloppy, set(quirks)
        self.runs: dict[str, dict] = {}
        self.lock = threading.Lock()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                server.handle(self, "GET")

            def do_POST(self):
                server.handle(self, "POST")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}{PREFIX}"

    def __enter__(self):
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def send(h, status: int, body) -> None:
        data = (body if isinstance(body, str) else json.dumps(body)).encode()
        h.send_response(status)
        h.send_header("Content-Type", "application/json" if not isinstance(body, str) else "text/plain")
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        h.wfile.write(data)

    def error(self, h, status: int, msg: str) -> None:
        self.send(h, status, {"msg": msg, "status_code": status})

    def state(self, run: dict) -> str:
        age = time.time() - run["created"]
        if run["canceled"] is not None:
            return "CANCELED" if time.time() - run["canceled"] > 0.2 else "CANCELING"
        if age < 0.2:
            return "QUEUED"
        if run["kind"] == "sleep" or age < 0.5:
            return "RUNNING"
        if run["kind"] == "hello" or (self.sloppy and run["kind"] == "fail"):
            return "COMPLETE"
        return "EXECUTOR_ERROR"

    def run_log(self, run_id: str) -> dict:
        run = self.runs[run_id]
        state = self.state(run)
        log = {"run_id": run_id, "request": run["request"], "state": state,
               "run_log": {"name": run["request"]["workflow_url"], "exit_code": None},
               "task_logs_url": f"{PREFIX}/runs/{run_id}/tasks", "outputs": {}}
        if state == "COMPLETE":
            log["run_log"]["exit_code"] = 0
            log["outputs"] = {"hello_out": {"class": "File", "location": f"file:///runs/{run_id}/hello.txt"}}
        elif state == "EXECUTOR_ERROR" and "cmd_only" in self.quirks:
            log["run_log"].update(exit_code=3, cmd=["sh", "-c", f"echo {MARKER} >&2; exit 3"])
        elif state == "EXECUTOR_ERROR":
            log["run_log"].update(exit_code=3, stderr=f"/ga4gh/wes/v1/runs/{run_id}/stderr")
        return log

    # ------------------------------------------------------------------ routing
    def handle(self, h, method: str) -> None:
        url = urlparse(h.path)
        path = url.path[len(PREFIX):] if url.path.startswith(PREFIX) else None
        if path is None:
            return self.error(h, 404, "not found")
        if self.token and h.headers.get("Authorization") != f"Bearer {self.token}":
            return self.error(h, 401, "missing or invalid credentials")
        parts = [p for p in path.split("/") if p]
        with self.lock:
            if method == "GET" and parts == ["service-info"]:
                return self.send(h, 200, self.service_info())
            if parts == ["runs"]:
                return self.list_runs(h, parse_qs(url.query)) if method == "GET" else self.submit(h)
            if len(parts) >= 2 and parts[0] == "runs":
                run_id, rest = parts[1], parts[2:]
                if run_id not in self.runs:
                    if self.sloppy and rest == ["status"]:
                        return self.send(h, 200, {"run_id": run_id, "state": "UNKNOWN"})
                    return self.error(h, 404, "The requested workflow run wasn't found")
                return self.run_endpoint(h, method, run_id, rest)
        return self.error(h, 404, "not found")

    def service_info(self) -> dict:
        versions = None if "odd_types" in self.quirks else ["v1.0"]
        return {"id": "org.example.fake-wes", "name": "Fake WES",
                "type": {"group": "org.ga4gh", "artifact": "wes", "version": "1.1.0"},
                "organization": {"name": "Example", "url": "https://example.org"}, "version": "1.0",
                "workflow_type_versions": {"CWL": {"workflow_type_version": versions}},
                "supported_wes_versions": ["1.1.0"], "supported_filesystem_protocols": ["file"],
                "workflow_engine_versions": {"fake": {"workflow_engine_version": ["1.0"]}},
                "default_workflow_engine_parameters": [], "system_state_counts": {},
                "auth_instructions_url": "https://example.org/auth", "tags": {}}

    def list_runs(self, h, query: dict) -> None:
        ids = sorted(self.runs, key=lambda i: self.runs[i]["created"], reverse=True)
        start = int(query.get("page_token", ["0"])[0])
        size = int(query.get("page_size", ["100"])[0])
        page = ids[start:start + size]
        token = str(start + size) if start + size < len(ids) else ""
        self.send(h, 200, {"runs": [{"run_id": i, "state": self.state(self.runs[i]), "tags": {}} for i in page],
                           "next_page_token": token})

    def submit(self, h) -> None:
        body = h.rfile.read(int(h.headers.get("Content-Length") or 0))
        ctype = h.headers.get("Content-Type", "")
        if ctype.startswith("application/json"):
            fields = json.loads(body or b"{}")
        else:
            fields, _ = parse_multipart(body, ctype)
        for key in ("workflow_url", "workflow_type", "workflow_type_version"):
            if not fields.get(key):
                return self.error(h, 400, f"{key} is required")
        if fields["workflow_type"] != "CWL":
            return self.error(h, 400, "unsupported workflow_type")
        if fields["workflow_type_version"] != "v1.0":
            return self.error(h, 400, "unsupported workflow_type_version")
        params = fields.get("workflow_params", "{}")
        try:
            params = json.loads(params) if isinstance(params, str) else params
        except ValueError:
            if self.sloppy:
                return self.send(h, 500, "Internal Server Error")
            return self.error(h, 400, "workflow_params is not valid JSON")
        name = fields["workflow_url"].rsplit("/", 1)[-1]
        kind = next((k for k in ("hello", "sleep", "fail", "broken") if name.startswith(k)), "hello")
        run_id = str(uuid.uuid4())
        self.runs[run_id] = {"created": time.time(), "canceled": None, "kind": kind,
                             "request": {"workflow_url": fields["workflow_url"],
                                         "workflow_type": fields["workflow_type"],
                                         "workflow_type_version": fields["workflow_type_version"],
                                         "workflow_params": params}}
        self.send(h, 200, {"run_id": len(self.runs) if "odd_types" in self.quirks else run_id})

    def run_endpoint(self, h, method: str, run_id: str, rest: list) -> None:
        run = self.runs[run_id]
        if method == "GET" and rest == []:
            return self.send(h, 200, self.run_log(run_id))
        if method == "GET" and rest == ["status"]:
            state = self.state(run)
            return self.send(h, 200, {"run_id": run_id, "state": [state] if "odd_types" in self.quirks else state})
        if method == "GET" and rest == ["tasks"]:
            return self.send(h, 200, {"task_logs": [], "next_page_token": ""})
        if method == "GET" and rest == ["stderr"]:
            return self.send(h, 200, MARKER + "\n" if run["kind"] == "fail" else "")
        if method == "POST" and rest == ["cancel"]:
            if self.state(run) not in ("COMPLETE", "EXECUTOR_ERROR", "SYSTEM_ERROR", "CANCELED"):
                run["canceled"] = time.time()
            return self.send(h, 200, {"run_id": run_id})
        return self.error(h, 404, "not found")
