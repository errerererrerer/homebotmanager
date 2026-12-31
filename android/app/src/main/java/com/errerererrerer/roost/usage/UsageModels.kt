package com.errerererrerer.roost.usage

import java.math.BigDecimal
import java.math.RoundingMode
import java.text.DecimalFormat
import java.text.DecimalFormatSymbols
import java.util.Locale
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

@Serializable
data class BotTokens(
    val bot: String,
    val input: Long?,
    val output: Long?,
    val cached: Long?
)

@Serializable
data class TokenTable(
    val today: List<BotTokens>,
    val week: List<BotTokens>,
    val month: List<BotTokens>? = null
)

@Serializable
data class CpuUsage(
    val percent: Double?,
    val watts: Double?,
    val cores: List<Double> = emptyList()
)

@Serializable
data class MemoryUsage(
    @SerialName("used_mb") val usedMb: Long,
    @SerialName("total_mb") val totalMb: Long
)

@Serializable
data class GpuUsage(
    val name: String?,
    val percent: Double?,
    @SerialName("memory_used_mb") val memoryUsedMb: Double?,
    @SerialName("memory_total_mb") val memoryTotalMb: Double?,
    val watts: Double?,
    @SerialName("limit_watts") val limitWatts: Double?,
    @SerialName("temperature_c") val temperatureC: Double?
)

@Serializable
data class PlugUsage(
    val watts: Double? = null
)

@Serializable
data class ModelSpeed(
    val state: String? = null,
    @SerialName("output_per_s") val outputPerSecond: Double? = null,
    @SerialName("input_per_s") val inputPerSecond: Double? = null
)

@Serializable
data class Usage(
    val tokens: TokenTable,
    val cpu: CpuUsage?,
    val memory: MemoryUsage?,
    val gpu: GpuUsage?,
    val plug: PlugUsage? = null,
    @SerialName("cpu_temperature_c") val cpuTemperatureC: Double? = null,
    @SerialName("model_speed") val modelSpeed: ModelSpeed? = null
)

enum class SpeedPhase {
    IDLE,
    READING,
    WRITING,
    UNKNOWN
}

fun ModelSpeed.phase(): SpeedPhase = when (state) {
    "idle" -> SpeedPhase.IDLE
    "reading" -> SpeedPhase.READING
    "writing" -> if (outputPerSecond == null) SpeedPhase.UNKNOWN else SpeedPhase.WRITING
    else -> SpeedPhase.UNKNOWN
}

private val usageJson = Json { ignoreUnknownKeys = true }

fun parseUsage(body: String): Usage? = try {
    usageJson.decodeFromString(Usage.serializer(), body)
} catch (_: IllegalArgumentException) {
    null
}

fun formatNumber(value: Double, locale: Locale): String =
    String.format(locale, "%.1f", value)

fun formatGb(valueMb: Double, locale: Locale): String =
    formatNumber(valueMb / 1024.0, locale)

fun compactCount(value: Long, locale: Locale): String {
    if (value < 1_000) return value.toString()
    val divisor = if (value >= 999_950) 1_000_000L else 1_000L
    val suffix = if (divisor == 1_000_000L) "M" else "k"
    val scaled = BigDecimal.valueOf(value).divide(
        BigDecimal.valueOf(divisor),
        1,
        RoundingMode.HALF_UP
    )
    val format = DecimalFormat("0.#", DecimalFormatSymbols.getInstance(locale))
    return format.format(scaled) + suffix
}

fun List<BotTokens>.totalOutput(): Long = sumOf { it.output ?: 0L }
