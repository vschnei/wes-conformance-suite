import json
import pathlib

import pytest
import yaml

from wes_conformance import config
from wes_conformance.cli import main
from wes_conformance.client import unknown_id_like
from wes_conformance.schemas import validate

from fake_wes import FakeWes

WORKFLOWS = pathlib.Path(__file__).resolve().parent.parent / "workflows" / "cwl"


def write_config(tmp_path, url, **extra):
    def wf(name):
        return {"workflow_type": "CWL", "workflow_type_version": "v1.0", "workflow_url": f"{name}.cwl",
                "attachments": [str(WORKFLOWS / f"{name}.cwl")]}
    cfg = {"name": "fake", "base_url": url, "wes_version": "1.1.0",
           "poll_interval": 0.1, "cancel_wait_running": 5, "cancel_timeout": 5, "run_timeout": 10,
           "error_run_timeout": 10, "deferred_timeout": 2, "cancel_settle": 0.1,
           "workflows": {"hello": wf("hello"), "slow": wf("sleep"), "failing": wf("fail"), "broken": wf("broken")},
           **extra}
    path = tmp_path / "fake.yaml"
    path.write_text(yaml.safe_dump(cfg))
    return path


def run_suite(tmp_path, cfg_path, *args):
    out = tmp_path / "report.json"
    code = main(["run", str(cfg_path), "--out", str(out), "-q", *args])
    return code, json.loads(out.read_text())


def statuses(report):
    return {cid: o["status"] for cid, o in report["results"].items()}


def test_conforming_server_passes_everything(tmp_path):
    with FakeWes() as wes:
        code, report = run_suite(tmp_path, write_config(tmp_path, wes.url))
    got = statuses(report)
    assert {cid for cid, s in got.items() if s != "PASS"} == {"E17"}, report["results"]
    assert got["E17"] == "NA"
    assert code == 0
    assert report["summary"]["conformance"]["score"] == "16/16"
    assert report["summary"]["errors"]["score"] == "16/16"


def test_authentication(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_TOKEN", "s3cret")
    with FakeWes(token="s3cret") as wes:
        cfg = write_config(tmp_path, wes.url, headers={"Authorization": "Bearer ${FAKE_TOKEN}"})
        code, report = run_suite(tmp_path, cfg, "--suite", "errors")
    assert statuses(report)["E17"] == "PASS"
    assert code == 0
    assert "s3cret" not in json.dumps(report)


def test_defects_are_reported(tmp_path):
    with FakeWes(sloppy=True) as wes:
        code, report = run_suite(tmp_path, write_config(tmp_path, wes.url), "--suite", "errors")
    got = statuses(report)
    assert got["E05"] == "FAIL"   # 500 for invalid JSON
    assert got["E08"] == "FAIL"   # 200 for an unknown run
    assert got["E11"] == "FAIL"   # failing workflow reported COMPLETE
    assert got["E16"] == "WARN"   # the 500 body is not an ErrorResponse
    assert code == 1


def test_unreachable_server(tmp_path):
    code, report = run_suite(tmp_path, write_config(tmp_path, "http://127.0.0.1:9/ga4gh/wes/v1"),
                             "--suite", "conformance")
    got = statuses(report)
    assert got["C01"] == "FAIL" and got["C05"] == "SKIP"
    assert code == 1


def test_config_errors(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text("base_url: http://x\nworkflows: {}\n")
    with pytest.raises(config.ConfigError, match="workflows.hello"):
        config.load(path)
    path.write_text("base_url: http://x\nheaders: {Authorization: '${UNSET_VARIABLE_XYZ}'}\n"
                    "workflows: {hello: {workflow_type: CWL, workflow_type_version: v1.0, workflow_url: x}}\n")
    with pytest.raises(config.ConfigError, match="UNSET_VARIABLE_XYZ"):
        config.load(path)
    assert main(["run", str(path)]) == 2


def test_examples_are_valid_configs():
    examples = pathlib.Path(__file__).resolve().parent.parent / "examples"
    paths = sorted(examples.glob("*.yaml"))
    assert paths
    for path in paths:
        cfg = config.load(path)
        assert cfg["workflows"]["hello"]


@pytest.mark.parametrize("issued", [None, "3f2b8a1e-0c4d-4e5f-9a6b-7c8d9e0f1a2b", "3f2b8a1e0c4d4e5f9a6b7c8d9e0f1a2b",
                                    "run-0042", "AbC123xyz", "01a27434-4b4e-7931-833a-735a4a121f13"])
def test_unknown_id_has_same_format(issued):
    new = unknown_id_like(issued)
    assert new != issued
    if issued:
        assert len(new) == len(issued)


def test_schema_validation():
    assert validate({"msg": "x", "status_code": 400}, "ErrorResponse", "1.1.0") == []
    assert validate({"run_id": "x", "state": "NOT_A_STATE"}, "RunStatus", "1.0.0")


def test_json_submission_and_wes_1_0(tmp_path):
    with FakeWes() as wes:
        cfg = write_config(tmp_path, wes.url, submit_as_json=True, wes_version="1.0.0")
        code, report = run_suite(tmp_path, cfg, "--suite", "errors")
    got = statuses(report)
    assert got["E10"] == "NA"
    assert {cid for cid, s in got.items() if s != "PASS"} == {"E10", "E17"}, report["results"]


def test_table(tmp_path, capsys):
    with FakeWes() as wes:
        run_suite(tmp_path, write_config(tmp_path, wes.url), "--suite", "errors")
    capsys.readouterr()
    assert main(["table", str(tmp_path / "report.json")]) == 0
    out = capsys.readouterr().out
    assert "| fake | 1.1.0 |" in out and "16/16" in out


def test_marker_in_command_is_not_stderr(tmp_path):
    with FakeWes(quirks={"cmd_only"}) as wes:
        _, report = run_suite(tmp_path, write_config(tmp_path, wes.url), "--suite", "errors")
    assert statuses(report)["E13"] == "FAIL"


def test_odd_response_types_do_not_crash(tmp_path):
    with FakeWes(quirks={"odd_types"}) as wes:
        code, report = run_suite(tmp_path, write_config(tmp_path, wes.url, run_timeout=1, error_run_timeout=1,
                                                         cancel_wait_running=1, cancel_timeout=1))
    assert code == 1   # failures, but no crash (3)
    assert statuses(report)["C02"] == "WARN"


@pytest.mark.parametrize("bad", [
    "workflows: {hello: {workflow_type: CWL, workflow_type_version: v1.0, workflow_url: x, attachments: [{name: a}]}}",
    "headers: [a, b]\nworkflows: {hello: {workflow_type: CWL, workflow_type_version: v1.0, workflow_url: x}}",
    "workflows: [hello]",
    "poll_interval: fast\nworkflows: {hello: {workflow_type: CWL, workflow_type_version: v1.0, workflow_url: x}}",
])
def test_invalid_configs_exit_2(tmp_path, bad):
    path = tmp_path / "bad.yaml"
    path.write_text("base_url: http://x\n" + bad + "\n")
    assert main(["run", str(path)]) == 2


def test_only_braced_variables_are_expanded(tmp_path, monkeypatch):
    monkeypatch.setenv("TOKEN_A", "abc")
    path = tmp_path / "c.yaml"
    path.write_text("base_url: http://x\nheaders: {Authorization: 'Bearer ${TOKEN_A}$HOME'}\n"
                    "workflows: {hello: {workflow_type: CWL, workflow_type_version: v1.0, workflow_url: x}}\n")
    assert config.load(path)["headers"]["Authorization"] == "Bearer abc$HOME"
