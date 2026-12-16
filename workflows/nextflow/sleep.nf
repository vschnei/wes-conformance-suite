nextflow.enable.dsl = 2

params.seconds = 600

process DO_SLEEP {
    input:
    val s
    script:
    """
    sleep ${s}
    """
}

workflow {
    DO_SLEEP(Channel.of(params.seconds))
}
