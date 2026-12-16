version 1.0

# Error-handling test. Writes a marker to stderr and exits 3.
workflow fail {
  call fail_task
}

task fail_task {
  command <<<
    echo "WES_ERROR_TEST_MARKER" >&2
    exit 3
  >>>
  runtime {
    docker: "ubuntu:24.04"
  }
}
