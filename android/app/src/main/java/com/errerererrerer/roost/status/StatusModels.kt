package com.errerererrerer.roost.status

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

@Serializable
data class BotInfo(
    val name: String,
    val state: String,
    val tasks: Int?,
    val label: String? = null
)

@Serializable
data class ModelInfo(
    val id: String,
    val label: String,
    val state: String? = null,
    val program: String? = null,
    val loaded: Boolean? = null
)

enum class ModelDisplayState {
    IN_MEMORY,
    ON_DISK,
    ACTIVE,
    INACTIVE,
    UNKNOWN,
    NONE
}

fun modelDisplayState(model: ModelInfo): ModelDisplayState {
    if (model.loaded == true) return ModelDisplayState.IN_MEMORY
    if (model.loaded == false) return ModelDisplayState.ON_DISK
    return when (model.state) {
        "active" -> ModelDisplayState.ACTIVE
        "inactive" -> ModelDisplayState.INACTIVE
        null -> ModelDisplayState.NONE
        else -> ModelDisplayState.UNKNOWN
    }
}

fun modelProgram(model: ModelInfo): String? = model.program?.takeIf { it.isNotBlank() }

fun modelUsedByBots(mode: String, model: ModelInfo): Boolean = mode == model.id

@Serializable
data class BotEntry(
    val name: String,
    val label: String
)

@Serializable
data class PlanProgress(
    val order: PlanOrder? = null,
    val waiting: List<WaitingOrder> = emptyList()
)

@Serializable
data class PlanOrder(
    val id: String,
    val plan: String,
    val repo: String? = null,
    val state: String? = null,
    val groups: List<PlanGroup> = emptyList(),
    @SerialName("name") val name: String? = null,
    @SerialName("started") val started: Long? = null,
    @SerialName("duration_seconds") val durationSeconds: Long? = null,
    @SerialName("expected_end") val expectedEnd: Double? = null
)

@Serializable
data class PlanHistoryPage(
    val orders: List<PlanOrder> = emptyList(),
    @SerialName("next_before") val nextBefore: String? = null,
    val more: Boolean = false
)

@Serializable
data class PlanGroup(
    val id: String,
    val title: String,
    val state: String? = null,
    val step: String? = null,
    val round: Int? = null,
    @SerialName("elapsed_seconds") val elapsedSeconds: Long? = null,
    @SerialName("started") val started: Long? = null,
    @SerialName("ended") val ended: Long? = null,
    @SerialName("duration_seconds") val durationSeconds: Long? = null,
    @SerialName("estimated_seconds") val estimatedSeconds: Double? = null
)

@Serializable
data class WaitingOrder(
    val id: String,
    val plan: String,
    val reason: String,
    @SerialName("name") val name: String? = null,
    @SerialName("started") val started: Long? = null
)

private val botNamePattern = Regex("^[a-z0-9][a-z0-9_-]{0,63}$")

@Serializable
data class ServerStatus(
    val mode: String,
    val bots: List<BotInfo>,
    @SerialName("queue_held") val queueHeld: Boolean,
    @SerialName("group_running") val groupRunning: Boolean?,
    val models: List<ModelInfo> = emptyList(),
    val approvals: Boolean = true,
    val repos: List<String> = emptyList(),
    val photos: Boolean? = null,
    @SerialName("plan_progress") val planProgress: PlanProgress? = null,
    @SerialName("request_time") val requestTime: Long? = null,
    val server: ServerInfo? = null
) {
    fun botEntries(): List<BotEntry> {
        val seen = mutableSetOf<String>()
        return bots.mapNotNull { bot ->
            if (!botNamePattern.matches(bot.name) || !seen.add(bot.name)) {
                return@mapNotNull null
            }
            val label = bot.label
            BotEntry(bot.name, if (label.isNullOrEmpty()) bot.name else label)
        }
    }
}

private val statusJson = Json { ignoreUnknownKeys = true }

/** Reads only what the version check needs, so that it also works when the rest of the answer has changed. */
@Serializable
private data class ServerPart(val server: ServerInfo? = null)

fun checkVersions(body: String, appVersion: String?): VersionProblem? = try {
    versionProblem(statusJson.decodeFromString(ServerPart.serializer(), body).server, appVersion)
} catch (_: IllegalArgumentException) {
    null
}

fun parseStatus(body: String): ServerStatus? = try {
    statusJson.decodeFromString(ServerStatus.serializer(), body)
} catch (_: IllegalArgumentException) {
    null
}

fun parsePlanHistory(body: String): PlanHistoryPage? = try {
    statusJson.decodeFromString(PlanHistoryPage.serializer(), body)
} catch (_: IllegalArgumentException) {
    null
}
