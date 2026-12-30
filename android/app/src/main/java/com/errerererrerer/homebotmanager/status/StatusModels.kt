package com.errerererrerer.homebotmanager.status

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
    val label: String
)

@Serializable
data class BotEntry(
    val name: String,
    val label: String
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
    val photos: Boolean? = null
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

fun parseStatus(body: String): ServerStatus? = try {
    statusJson.decodeFromString(ServerStatus.serializer(), body)
} catch (_: IllegalArgumentException) {
    null
}
