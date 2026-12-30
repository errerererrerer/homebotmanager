package com.errerererrerer.homebotmanager.mode

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

@Serializable
data class JobStarted(@SerialName("job_id") val jobId: String)

@Serializable
data class ModeJob(
    val status: String,
    val detail: String? = null,
    val reason: String? = null
)

private val modeJson = Json { ignoreUnknownKeys = true }
private val jobIdPattern = Regex("[0-9a-f]{32}")

fun parseJobStarted(body: String): JobStarted? = try {
    modeJson.decodeFromString(JobStarted.serializer(), body)
        .takeIf { jobIdPattern.matches(it.jobId) }
} catch (_: IllegalArgumentException) {
    null
}

fun parseModeJob(body: String): ModeJob? = try {
    modeJson.decodeFromString(ModeJob.serializer(), body)
} catch (_: IllegalArgumentException) {
    null
}
