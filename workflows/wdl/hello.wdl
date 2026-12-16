version 1.0

workflow hello {
  input {
    String message = "Hello World"
  }
  call say_hello { input: message = message }
  output {
    File hello_out = say_hello.out
  }
}

task say_hello {
  input {
    String message
  }
  command <<<
    echo "~{message}" > hello.txt
  >>>
  output {
    File out = "hello.txt"
  }
  runtime {
    docker: "ubuntu:24.04"
  }
}
