package com.errerererrerer.roost.usage

import com.errerererrerer.roost.formatDateText
import java.math.BigDecimal
import java.math.RoundingMode
import java.text.DecimalFormat
import java.text.DecimalFormatSymbols
import java.time.ZoneId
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
    val month: List<BotTokens>? = null,
    @SerialName("all_time") val allTime: List<BotTokens>? = null,
    @SerialName("all_time_since") val allTimeSince: Long? = null
) {
    fun periods(): List<UsagePeriod> = buildList {
        add(UsagePeriod.TODAY)
        add(UsagePeriod.WEEK)
        if (month != null) add(UsagePeriod.MONTH)
        if (allTime != null) add(UsagePeriod.ALL_TIME)
    }

    fun rows(period: UsagePeriod): List<BotTokens> = when (period) {
        UsagePeriod.TODAY -> today
        UsagePeriod.WEEK -> week
        UsagePeriod.MONTH -> month.orEmpty()
        UsagePeriod.ALL_TIME -> allTime.orEmpty()
    }
}

enum class UsagePeriod {
    TODAY,
    WEEK,
    MONTH,
    ALL_TIME
}

@Serializable
data class CpuUsage(
    val percent: Double?,
    val watts: Double?,
    val cores: List<Double> = emptyList(),
    val name: String? = null,
    @SerialName("core_count") val coreCount: Int? = null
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
    @SerialName("temperature_c") val temperatureC: Double?,
    val experimental: Boolean = false
) {
    fun hasData(): Boolean =
        percent != null || memoryUsedMb != null || memoryTotalMb != null || temperatureC != null
}

data class GpuPower(
    val number: Int?,
    val name: String?,
    val watts: Double,
    val limitWatts: Double?,
    val maximum: Maximum? = null
)

@Serializable
data class Maximum(
    val value: Double,
    val time: Long
)

@Serializable
data class GpuMaxima(
    val percent: Maximum? = null,
    val watts: Maximum? = null,
    @SerialName("temperature_c") val temperatureC: Maximum? = null
)

@Serializable
data class UsageMaxima(
    val since: Long? = null,
    @SerialName("cpu_percent") val cpuPercent: Maximum? = null,
    @SerialName("cpu_temperature_c") val cpuTemperatureC: Maximum? = null,
    @SerialName("cpu_watts") val cpuWatts: Maximum? = null,
    @SerialName("memory_used_mb") val memoryUsedMb: Maximum? = null,
    @SerialName("output_per_s") val outputPerSecond: Maximum? = null,
    @SerialName("plug_watts") val plugWatts: Maximum? = null,
    val gpus: List<GpuMaxima> = emptyList()
)

fun gpuPowers(cards: List<GpuUsage>?, maxima: UsageMaxima? = null): List<GpuPower> {
    val all = cards.orEmpty()
    return all.mapIndexedNotNull { index, card ->
        card.watts?.let { watts ->
            GpuPower(
                number = (index + 1).takeIf { all.size > 1 },
                name = card.name,
                watts = watts,
                limitWatts = card.limitWatts,
                maximum = maxima?.gpus?.getOrNull(index)?.watts
            )
        }
    }
}

@Serializable
data class PlugUsage(
    val watts: Double? = null
)

@Serializable
data class ModelSpeed(
    val state: String? = null,
    @SerialName("output_per_s") val outputPerSecond: Double? = null,
    @SerialName("input_per_s") val inputPerSecond: Double? = null,
    val program: String? = null
)

@Serializable
data class ResponseBot(
    val bot: String? = null,
    @SerialName("output_tokens") val outputTokens: Long? = null,
    @SerialName("response_count") val responseCount: Long? = null,
    @SerialName("tokens_per_response") val tokensPerResponse: Double? = null
)

@Serializable
data class ResponsePeriod(
    @SerialName("output_tokens") val outputTokens: Long? = null,
    @SerialName("response_count") val responseCount: Long? = null,
    @SerialName("tokens_per_response") val tokensPerResponse: Double? = null,
    @SerialName("tokens_per_conversation") val tokensPerConversation: Double? = null,
    @SerialName("tok_s") val tokS: Double? = null,
    @SerialName("ttft_s") val ttftS: Double? = null,
    @SerialName("response_s") val responseS: Double? = null,
    val since: Double? = null,
    val complete: Boolean? = null,
    val bots: List<ResponseBot> = emptyList()
)

@Serializable
data class HourlyResponse(
    @SerialName("hour_start") val hourStart: Long? = null,
    @SerialName("tok_s") val tokS: Double? = null
)

@Serializable
data class ResponseStats(
    val today: ResponsePeriod? = null,
    val week: ResponsePeriod? = null,
    val month: ResponsePeriod? = null,
    @SerialName("all_time") val allTime: ResponsePeriod? = null,
    @SerialName("last_hour") val lastHour: Double? = null,
    @SerialName("last_24h") val last24h: Double? = null,
    @SerialName("last_7d") val last7d: Double? = null,
    @SerialName("max_7d") val max7d: Double? = null,
    val hourly: List<HourlyResponse> = emptyList()
) {
    fun period(period: UsagePeriod): ResponsePeriod? = when (period) {
        UsagePeriod.TODAY -> today
        UsagePeriod.WEEK -> week
        UsagePeriod.MONTH -> month
        UsagePeriod.ALL_TIME -> allTime
    }
}

@Serializable
data class Usage(
    val tokens: TokenTable,
    val cpu: CpuUsage?,
    val memory: MemoryUsage?,
    val gpu: GpuUsage?,
    val plug: PlugUsage? = null,
    @SerialName("cpu_temperature_c") val cpuTemperatureC: Double? = null,
    @SerialName("model_speed") val modelSpeed: ModelSpeed? = null,
    val gpus: List<GpuUsage>? = null,
    @SerialName("uptime_seconds") val uptimeSeconds: Long? = null,
    @SerialName("response_stats") val responseStats: ResponseStats? = null,
    val maxima: UsageMaxima? = null
) {
    fun gpuCards(): List<GpuUsage>? = when {
        gpus != null -> gpus
        gpu != null -> listOf(gpu)
        else -> null
    }
}

enum class SpeedPhase {
    IDLE,
    READING,
    WRITING,
    NOT_REPORTED,
    UNKNOWN
}

fun ModelSpeed.phase(): SpeedPhase = when (state) {
    "idle" -> SpeedPhase.IDLE
    "reading" -> SpeedPhase.READING
    "writing" -> if (outputPerSecond == null) SpeedPhase.UNKNOWN else SpeedPhase.WRITING
    "loaded" -> SpeedPhase.NOT_REPORTED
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

fun formatDate(epochSeconds: Long, locale: Locale, zone: ZoneId): String =
    formatDateText(epochSeconds, locale, zone)

fun compactCount(value: Long, locale: Locale): String {
    if (value < 1_000) return value.toString()
    val (divisor, suffix) = when {
        value >= 999_950_000L -> 1_000_000_000L to "G"
        value >= 999_950L -> 1_000_000L to "M"
        else -> 1_000L to "k"
    }
    val scaled = BigDecimal.valueOf(value).divide(
        BigDecimal.valueOf(divisor),
        1,
        RoundingMode.HALF_UP
    )
    val format = DecimalFormat("0.#", DecimalFormatSymbols.getInstance(locale))
    return format.format(scaled) + suffix
}

fun List<BotTokens>.totalOutput(): Long = sumOf { it.output ?: 0L }
