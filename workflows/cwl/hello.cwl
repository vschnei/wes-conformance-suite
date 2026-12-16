cwlVersion: v1.0
class: CommandLineTool
baseCommand: echo
stdout: hello.txt
inputs:
  message:
    type: string
    default: "Hello World"
    inputBinding: {position: 1}
outputs:
  hello_out:
    type: stdout
