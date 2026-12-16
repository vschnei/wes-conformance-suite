nextflow.enable.dsl = 2

// Error-handling test. Writes a marker to stderr and exits 3.
process FAIL {
    script:
    """
    echo WES_ERROR_TEST_MARKER >&2
    exit 3
    """
}

workflow {
    FAIL()
}
