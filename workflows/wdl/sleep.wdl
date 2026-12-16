version 1.0

workflow sleeper {
  input {
    Int seconds = 600
  }
  call do_sleep { input: seconds = seconds }
}

task do_sleep {
  input {
    Int seconds
  }
  command <<<
    sleep ~{seconds}
  >>>
  runtime {
    docker: "ubuntu:24.04"
  }
}
