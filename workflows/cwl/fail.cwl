cwlVersion: v1.0
class: CommandLineTool
doc: Error-handling test. Writes a marker to stderr and exits 3.
baseCommand: [sh, -c]
arguments: ["echo WES_ERROR_TEST_MARKER >&2; exit 3"]
inputs:
  message:
    type: string
    default: unused
outputs: []
