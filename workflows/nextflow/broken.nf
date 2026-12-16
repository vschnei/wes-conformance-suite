nextflow.enable.dsl = 2

process BROKEN {
    script:
    """
    echo unterminated
workflow {
    BROKEN(
