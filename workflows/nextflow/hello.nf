nextflow.enable.dsl = 2

params.message = "Hello World"
params.outdir  = "results"

process SAY_HELLO {
    publishDir params.outdir, mode: 'copy'
    input:
    val message
    output:
    path 'hello.txt'
    script:
    """
    echo '${message}' > hello.txt
    """
}

workflow {
    SAY_HELLO(Channel.of(params.message))
}
