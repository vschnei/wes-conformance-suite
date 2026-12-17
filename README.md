# wes-conformance

Black-box tests for [GA4GH Workflow Execution Service (WES)](https://github.com/ga4gh/workflow-execution-service-schemas)
servers. Point the suite at a running server and it checks:

- **Conformance (C01–C16):** the core endpoints and run states of a successful run.
- **Error handling (E01–E17):** invalid requests, unknown run ids, failing and invalid workflows, and the format
  of error responses.

The expected behaviour comes from the WES specification, version 1.0.0 or 1.1.0. Response bodies are validated
against the JSON schemas of the official WES OpenAPI documents, which ship with the suite. Every check works the
same for every server; a small YAML file only tells the suite where the server is and which workflows to submit.

The suite is useful for:
- checking an implementation before a release;
- testing a server in CI during development;
- comparing several implementations.

## Install

Python 3.10 or later. Clone the repository, because the example configs and test workflows are not part of
the Python package:

```bash
git clone https://github.com/vschnei/wes-conformance-suite
cd wes-conformance-suite
pip install .
```

## Quick start

1. Start your WES server.
2. Copy the example for your workflow language from [`examples/`](examples/) into the same folder.
   Attachment paths are relative to the config file.
3. Set `base_url` and `wes_version`.
4. Set `workflow_type` and `workflow_type_version` exactly as your server lists them in `GET /service-info`.
   Otherwise C02 warns, and if the server rejects the valid request, E01–E06 are skipped.
5. Run:

```bash
wes-conformance run examples/my-server.yaml
```

```
== my-server  http://localhost:8080/ga4gh/wes/v1  (WES 1.1.0)
-- conformance
  C01 PASS GET /service-info returns valid ServiceInfo
  C02 PASS service-info advertises the tested workflow type
  ...
-- errors
  E04 FAIL POST /runs with unsupported workflow_type_version -> 400  -- accepted (HTTP 200, run 44da…); states: COMPLETE
  ...
conformance: 16/16 passed (0 warn, 0 fail, 0 skipped)
errors: 15/16 passed (0 warn, 1 fail, 0 skipped)
report: my-server.json
```

Options:
- `--suite conformance` or `--suite errors` runs only one part.
- `--out FILE` sets the report path.
- `-q` prints only the summary.

The run takes a few minutes. It is dominated by the workflows themselves and the cancel test, which needs a run
that is still `RUNNING`.

The JSON report contains:
- every outcome with a detail message;
- the run states observed;
- every HTTP request and response, with request headers never recorded.

To compare several servers, put their reports in one Markdown table:

```bash
wes-conformance table reports/*.json
```

### Exit codes

| Code | Meaning |
|---|---|
| 0 | no check failed (warnings and skips are allowed) |
| 1 | at least one check failed |
| 2 | the config is invalid |
| 3 | the suite itself crashed; please report this |

You can therefore use the suite as a CI step: start the server, run `wes-conformance run ci.yaml`, and keep the
report as an artifact.

## Configuration

```yaml
name: my-server                                  # report label (default: file name)
base_url: http://localhost:8080/ga4gh/wes/v1     # required
wes_version: "1.1.0"                             # 1.0.0 or 1.1.0: the version the server implements
headers:                                         # optional; ${VAR} is read from the environment
  Authorization: "Bearer ${WES_TOKEN}"
workflows:
  hello:   {...}   # required: a short workflow that must end COMPLETE and produce hello.txt
  slow:    {...}   # a workflow that runs for minutes (cancel test, C11-C12)
  failing: {...}   # a valid workflow whose task writes WES_ERROR_TEST_MARKER to stderr and exits 3 (E11-E13)
  broken:  {...}   # a syntactically invalid workflow document (E14)
```

Checks whose workflow is not configured are reported as `SKIP`.

Each workflow takes the fields of a WES `RunRequest`, plus `attachments`:

```yaml
hello:
  workflow_type: CWL                 # as advertised in GET /service-info
  workflow_type_version: v1.0        # quote numbers: "1.0", not 1.0
  workflow_url: hello.cwl            # an attachment name, or an http(s) URL
  workflow_params: {message: Hello World}
  attachments:                       # sent as workflow_attachment; paths relative to the config file
    - ../workflows/cwl/hello.cwl
    - {path: ../workflows/snakemake/hello/Snakefile, name: Snakefile}   # to rename the file
  # optional: workflow_engine, workflow_engine_version, workflow_engine_parameters, tags
```

Optional settings, with defaults:

| Key | Default | Meaning |
|---|---|---|
| `implementation_version`, `notes` | `""` | free text copied into the report |
| `verify_tls` | `true` | verify HTTPS certificates |
| `submit_as_json` | `false` | send POST /runs as JSON instead of multipart/form-data. This is not in the specification; use it only if your server requires it. In this mode E05 sends `workflow_params` as a string instead of an object. |
| `poll_interval` | `3` | seconds between status requests |
| `run_timeout` | `900` | seconds for the hello run to finish |
| `cancel_wait_running` | `120` | seconds to wait for the slow run to be `RUNNING` before cancelling |
| `cancel_timeout` | `180` | seconds for a cancelled run to reach `CANCELED` |
| `expected_output` | `hello` | text expected somewhere in `RunLog.outputs` of the hello run |
| `error_run_timeout` | `600` | seconds for the failing and broken runs to finish |
| `deferred_timeout` | `300` | seconds for invalid requests that were accepted anyway to finish |
| `cancel_settle` | `5` | seconds to wait after cancelling a finished run before re-reading its state |

## Test workflows

[`workflows/`](workflows/) has the four workflows in CWL, WDL, Nextflow and Snakemake:

| Role | What it does |
|---|---|
| `hello` | writes `Hello World` to `hello.txt` |
| `sleep` | sleeps 600 s (`slow` role) |
| `fail` | writes `WES_ERROR_TEST_MARKER` to stderr and exits with code 3 |
| `broken` | is not a valid document in its language |

Other languages work too. Write the same four workflows and keep the same behaviour; the failing workflow must
write exactly `WES_ERROR_TEST_MARKER` to stderr.

**Servers that only run workflows from a URL or a repository:** publish these workflows there and set
`workflow_url`, and if necessary `workflow_engine_parameters`. C09 needs an output whose name or content mentions
`hello`, so the hello workflow must publish `hello.txt` as an output.

For Nextflow, this repository can be used directly: its [`nextflow.config`](nextflow.config) sets
`manifest.mainScript` to `workflows/nextflow/hello.nf`, which publishes `hello.txt` to `params.outdir`. Pin a
commit:

```yaml
  hello:
    workflow_type: NFL
    workflow_type_version: DSL2
    workflow_url: https://github.com/vschnei/wes-conformance-suite
    workflow_params: {message: Hello World}
    workflow_engine_parameters: {revision: <full commit SHA>}
```

## Checks

Outcomes:
- **PASS**: behaves as specified.
- **WARN**: partly; see the criteria below.
- **FAIL**: does not behave as specified.
- **SKIP**: could not be tested, because a prerequisite failed or no workflow was configured.
- **NA**: not part of the configured WES version, or of this deployment.

The score is the number of passed checks out of the applicable ones; NA does not count.

### Conformance

| ID | Check | PASS | WARN |
|---|---|---|---|
| C01 | `GET /service-info` | 200 with a valid ServiceInfo | – |
| C02 | ServiceInfo lists the hello workflow type | type and version listed | type listed, version not |
| C03 | `GET /runs` | 200 with a valid RunListResponse | – |
| C04 | `POST /runs` with the hello workflow (multipart/form-data) | 200 with a valid RunId | another 2xx with a run_id |
| C05 | `GET /runs/{id}/status` | 200 with a valid RunStatus, state in the State enum | – |
| C06 | the hello run reaches a terminal state within `run_timeout` | yes | – |
| C07 | the hello run ends `COMPLETE` | yes | – |
| C08 | `GET /runs/{id}` | valid RunLog; state agrees with /status | `run_id`, `state` or `request` empty |
| C09 | `RunLog.outputs` reports the result | mentions `expected_output` | outputs present, without it (FAIL: empty or missing) |
| C10 | `GET /runs` lists the run (following `next_page_token`) | yes | – |
| C11 | `POST /runs/{id}/cancel` on the slow run | 200 with a valid RunId | – |
| C12 | the cancelled run reaches `CANCELED` | yes | stays `CANCELING` |
| C13 | `GET /runs/{unknown id}` (same format as an issued id) | 404 with an ErrorResponse whose `status_code` is 404 | 404 with another body |
| C14 | `GET /runs?page_size=1` | at most one run returned | – |
| C15 | `GET /runs/{id}/tasks` (WES 1.1 only) | 200 with a valid TaskListResponse | – |
| C16 | every observed state | is in the State enum of the configured version, and no run leaves a terminal state | – |

### Error handling

Before E01–E06, the valid hello request is submitted again as a baseline. If the server rejects it, the rejection
of an invalid request proves nothing, so the submission checks are skipped.

| ID | Check | PASS | WARN | FAIL |
|---|---|---|---|---|
| E01 | POST /runs without `workflow_url` | 400 | other 4xx; or accepted and the run ends in an error state | 5xx; accepted and the run completes or never ends |
| E02 | … without `workflow_type` | 〃 | 〃 | 〃 |
| E03 | … with an unsupported `workflow_type` | 〃 | 〃 | 〃 |
| E04 | … with an unsupported `workflow_type_version` (`999.999`) | 〃 | 〃 | 〃 |
| E05 | … with `workflow_params` that are not valid JSON | 〃 | 〃 | 〃 |
| E06 | … with an empty request | 〃 | 〃 | 〃 |
| E07 | `GET /runs/{unknown}` | 404 | other 4xx | 2xx, 5xx |
| E08 | `GET /runs/{unknown}/status` | 〃 | 〃 | 〃 |
| E09 | `POST /runs/{unknown}/cancel` | 〃 | 〃 | 〃 |
| E10 | `GET /runs/{unknown}/tasks` (WES 1.1 only) | 〃 | 〃 | 〃 |
| E11 | final state of the failing workflow | `EXECUTOR_ERROR` | `SYSTEM_ERROR` | `COMPLETE`, or no terminal state |
| E12 | exit code of the failed run (`run_log` or task logs) | non-zero exit code reported | – | none, or only 0 |
| E13 | the failing task's stderr | marker found in `stderr`, `stdout` or `system_logs` of the run or task logs, inline or by following the URL there | log references present, but marker not retrievable | no log information |
| E14 | the broken workflow | rejected with 4xx, or the run ends in an error state | – | 5xx, `COMPLETE`, or no terminal state |
| E15 | `POST /runs/{id}/cancel` on a finished run | no 5xx, state unchanged | – | 5xx, or state changes |
| E16 | every 4xx/5xx body from the WES API in E01–E15 (log files fetched in E13 excluded) | all are `ErrorResponse` with a matching `status_code` | some | none |
| E17 | a request without the configured `headers` (only if `headers` are set) | 401 or 403 | other 4xx | anything else |

The specification asks for 400 at submission but does not forbid validating later. A request that is accepted and
whose run then fails is therefore scored WARN, not FAIL. The specification does not define cancelling a finished
run, so E15 accepts any answer below 500 as long as the state stays the same.

## Limitations

- **Black box:** the suite only sees the API, so it cannot tell why a check failed. The JSON report includes every
  request and response, which helps to find out.
- **One workflow per role:** engine-specific failures (missing inputs, unavailable containers, out of memory,
  preemption) are not tested.
- **Run listing:** C10 and C14 assume that `GET /runs` lists the runs of the configured credentials.

## Development

```bash
pip install -e '.[test]'
pytest
```

The self-tests run the suite against [`tests/fake_wes.py`](tests/fake_wes.py), an in-memory WES 1.1.0 server
without a workflow engine. The test suite has two modes:
- the conforming mode must pass every check;
- the defective mode (`sloppy=True`) must fail the expected ones.

When you change a check, update the table in this README and add a test.

Code layout ([`src/wes_conformance/`](src/wes_conformance/)):

| File | Contents |
|---|---|
| `conformance.py`, `errors.py` | the checks, in the order they run |
| `client.py` | HTTP client that records every exchange and the run states |
| `schemas.py` and `schemas/` | OpenAPI documents of WES 1.0.0 and 1.1.0, and of service-info 1.0.0 |
| `config.py` | config loading and defaults |
| `cli.py` | the command line |

## License

[Apache License 2.0](LICENSE). The files in `src/wes_conformance/schemas/` are the GA4GH WES and service-info API
definitions, also under Apache 2.0.
