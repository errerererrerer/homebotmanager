package com.errerererrerer.homebotmanager.mode

import org.junit.Assert.assertEquals
import org.junit.Test

class ModeModelsTest {
    private val jobId = "0123456789abcdef0123456789abcdef"

    @Test
    fun parsesJobStartedAndRejectsInvalidIdentifiers() {
        assertEquals(JobStarted(jobId), parseJobStarted("{\"job_id\":\"$jobId\"}"))
        assertEquals(null, parseJobStarted("{\"job_id\":\"abc\"}"))
        assertEquals(null, parseJobStarted("{\"job_id\":\"${jobId.uppercase()}\"}"))
        assertEquals(null, parseJobStarted("{}"))
        assertEquals(null, parseJobStarted("not JSON"))
    }

    @Test
    fun parsesFailedJobWithAndWithoutReason() {
        assertEquals(
            ModeJob("failed", "script failed", "output"),
            parseModeJob("{\"status\":\"failed\",\"detail\":\"script failed\",\"reason\":\"output\"}")
        )
        assertEquals(
            ModeJob("failed", "script failed", null),
            parseModeJob("{\"status\":\"failed\",\"detail\":\"script failed\"}")
        )
    }

    @Test
    fun rejectsInvalidModeJobResponses() {
        assertEquals(null, parseModeJob("{}"))
        assertEquals(null, parseModeJob("{\"status\":null}"))
        assertEquals(null, parseModeJob("not JSON"))
    }
}
