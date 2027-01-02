package com.errerererrerer.roost.usage

import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.errerererrerer.roost.R
import com.errerererrerer.roost.durationParts
import com.errerererrerer.roost.formatDateTimeText
import com.errerererrerer.roost.status.StatusError
import com.errerererrerer.roost.status.statusBelowName
import com.errerererrerer.roost.theme.RoostCard
import com.errerererrerer.roost.theme.SectionTitle
import com.errerererrerer.roost.theme.SecondaryButton
import java.time.ZoneId
import java.util.Locale

internal fun responseSinceText(since: Double?, locale: Locale, zone: ZoneId): String? =
    since?.let { formatDate(it.toLong(), locale, zone) }

internal data class UsageMetric(val text: Int, val value: Double)

internal fun speedMetrics(stats: ResponseStats): List<UsageMetric> = buildList {
    stats.lastHour?.let { add(UsageMetric(R.string.usage_last_hour, it)) }
    stats.last24h?.let { add(UsageMetric(R.string.usage_last_24h, it)) }
    stats.last7d?.let { add(UsageMetric(R.string.usage_last_7d, it)) }
    stats.max7d?.let { add(UsageMetric(R.string.usage_max_7d, it)) }
}

internal fun responseMetrics(stats: ResponseStats?, period: UsagePeriod): List<UsageMetric> {
    val responsePeriod = stats?.period(period) ?: return emptyList()
    return buildList {
        responsePeriod.tokensPerResponse?.let {
            add(UsageMetric(R.string.usage_tokens_per_response, it))
        }
        responsePeriod.tokensPerConversation?.let {
            add(UsageMetric(R.string.usage_tokens_per_conversation, it))
        }
        responsePeriod.tokS?.let { add(UsageMetric(R.string.usage_tok_s, it)) }
        responsePeriod.ttftS?.let { add(UsageMetric(R.string.usage_ttft_s, it)) }
        responsePeriod.responseS?.let { add(UsageMetric(R.string.usage_response_s, it)) }
    }
}

internal fun coreRows(coreCount: Int, columns: Int): List<List<Int>> =
    (0 until coreCount).chunked(columns)

@Composable
fun UsageScreen(
    viewModel: UsageViewModel,
    onPairAgain: () -> Unit,
    scrollState: ScrollState,
    botLabels: Map<String, String> = emptyMap(),
    modifier: Modifier = Modifier
) {
    val state by viewModel.state.collectAsStateWithLifecycle()
    val period = rememberSaveable { mutableStateOf(UsagePeriod.TODAY) }
    val locale = LocalConfiguration.current.locales[0]

    Column(
        modifier = modifier.fillMaxSize().verticalScroll(scrollState).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        if (state.loading && state.usage == null) {
            CircularProgressIndicator()
        }
        val usage = state.usage
        if (usage != null) {
            UptimeRow(usage.uptimeSeconds)
            val maxima = usage.maxima
            CpuSection(usage.cpu, usage.cpuTemperatureC, maxima, locale)
            RamSection(usage.memory, maxima?.memoryUsedMb, locale)
            GpuCards(usage.gpuCards(), maxima, locale)
            PowerSection(usage, locale)
            val periods = usage.tokens.periods()
            val effectivePeriod = if (period.value in periods) period.value else periods.last()
            TokensSection(
                tokens = usage.tokens,
                modelSpeed = usage.modelSpeed,
                maximumSpeed = maxima?.outputPerSecond,
                period = effectivePeriod,
                onPeriodChange = { period.value = it },
                locale = locale,
                botLabels = botLabels
            )
            ResponseStatsSection(
                stats = usage.responseStats,
                period = effectivePeriod,
                locale = locale,
                botLabels = botLabels
            )
        } else if (!state.loading && state.error == null) {
            Text(text = noDataText(R.string.usage_title))
        }
        val error = state.error
        if (error != null) {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    text = stringResource(usageErrorText(error)),
                    color = MaterialTheme.colorScheme.error
                )
                if (error == StatusError.UNPAIRED) {
                    Button(
                        onClick = onPairAgain,
                        modifier = Modifier.heightIn(min = 48.dp)
                    ) {
                        Text(text = stringResource(R.string.pair))
                    }
                }
            }
        }
        val maximaSince = usage?.maxima?.since
        if (maximaSince != null) {
            Text(
                text = stringResource(R.string.usage_maxima_since, formatMoment(maximaSince, locale)),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
        }
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            SecondaryButton(
                text = stringResource(R.string.refresh),
                onClick = viewModel::refresh
            )
            if (usage?.maxima != null) {
                SecondaryButton(
                    text = stringResource(R.string.usage_maxima_reset),
                    onClick = viewModel::resetMaxima
                )
            }
        }
    }
}

@Composable
private fun UptimeRow(uptimeSeconds: Long?) {
    if (uptimeSeconds == null) return
    val parts = durationParts(uptimeSeconds, includeDays = true)
    val text = when {
        parts.days > 0L -> stringResource(
            R.string.usage_uptime_days,
            parts.days,
            parts.hours,
            parts.minutes
        )
        parts.hours > 0L -> stringResource(
            R.string.usage_uptime_hours,
            parts.hours,
            parts.minutes
        )
        else -> stringResource(R.string.usage_uptime_minutes, parts.minutes)
    }
    Column(
        modifier = Modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        SectionTitle(text = stringResource(R.string.usage_uptime_label))
        RoostCard {
            Text(
                text = text,
                style = MaterialTheme.typography.titleMedium,
                color = MaterialTheme.colorScheme.primary
            )
        }
    }
}

@Composable
internal fun UsageMetricRow(
    label: String,
    value: String?,
    modifier: Modifier = Modifier
) {
    if (statusBelowName(LocalConfiguration.current.fontScale)) {
        Column(
            modifier = modifier.fillMaxWidth(),
            verticalArrangement = Arrangement.spacedBy(2.dp)
        ) {
            Text(text = label)
            if (value != null && value.isNotEmpty()) {
                Text(
                    text = value,
                    style = MaterialTheme.typography.titleMedium
                )
            }
        }
    } else {
        Row(
            modifier = modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Text(text = label, modifier = Modifier.weight(1f))
            if (value != null && value.isNotEmpty()) {
                Text(
                    text = value,
                    style = MaterialTheme.typography.titleMedium
                )
            }
        }
    }
}

@Composable
internal fun UsagePeriodSwitch(
    periods: List<UsagePeriod>,
    selected: UsagePeriod,
    onPeriodChange: (UsagePeriod) -> Unit,
    modifier: Modifier = Modifier
) {
    Surface(
        modifier = modifier.fillMaxWidth(),
        color = MaterialTheme.colorScheme.surfaceVariant,
        shape = MaterialTheme.shapes.large
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(4.dp)
                .horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(4.dp)
        ) {
            for (period in periods) {
                val label = when (period) {
                    UsagePeriod.TODAY -> R.string.usage_today
                    UsagePeriod.WEEK -> R.string.usage_week
                    UsagePeriod.MONTH -> R.string.usage_month
                    UsagePeriod.ALL_TIME -> R.string.usage_all_time
                }
                val isSelected = period == selected
                Box(
                    modifier = Modifier
                        .clip(MaterialTheme.shapes.large)
                        .background(
                            color = if (isSelected) {
                                MaterialTheme.colorScheme.surfaceContainer
                            } else {
                                Color.Transparent
                            }
                        )
                        .selectable(
                            selected = isSelected,
                            onClick = { onPeriodChange(period) },
                            role = Role.Tab
                        )
                        .heightIn(min = 48.dp)
                        .padding(horizontal = 12.dp),
                    contentAlignment = Alignment.Center
                ) {
                    Text(
                        text = stringResource(label),
                        maxLines = 1,
                        softWrap = false
                    )
                }
            }
        }
    }
}

@Composable
private fun UsageBotRow(
    name: String,
    value: String?,
    details: List<String>,
    modifier: Modifier = Modifier
) {
    Column(
        modifier = modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(2.dp)
    ) {
        UsageMetricRow(label = name, value = value)
        for (detail in details) {
            Text(
                text = detail,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
        }
    }
}

@Composable
private fun CpuSection(cpu: CpuUsage?, temperatureC: Double?, maxima: UsageMaxima?, locale: Locale) {
    Column(
        modifier = Modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        SectionTitle(text = stringResource(R.string.usage_cpu))
        RoostCard {
            Column(
                modifier = Modifier.fillMaxWidth(),
                verticalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                val name = cpu?.name
                if (name != null) {
                    Text(
                        text = name,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
                val percent = cpu?.percent
                if (percent != null) {
                    UsageMetricRow(
                        label = stringResource(R.string.usage_cpu_total_label),
                        value = stringResource(
                            R.string.usage_percent,
                            formatNumber(percent, locale)
                        )
                    )
                    UsageProgress(percent)
                    MaximumText(maxima?.cpuPercent, R.string.usage_percent, locale)
                } else {
                    Text(
                        text = noDataText(R.string.usage_cpu),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
                val temperature = temperatureC
                if (temperature != null) {
                    Text(
                        text = stringResource(
                            R.string.usage_cpu_temperature,
                            formatNumber(temperature, locale)
                        ),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                    MaximumText(maxima?.cpuTemperatureC, R.string.usage_degrees, locale)
                }
                val cores = cpu?.cores.orEmpty()
                val coreCount = cpu?.coreCount
                if (cores.isNotEmpty()) {
                    val summary = if (coreCount != null) {
                        stringResource(R.string.usage_cpu_cores, coreCount, cores.size)
                    } else {
                        stringResource(R.string.usage_cpu_threads, cores.size)
                    }
                    Text(
                        text = summary,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
                val fontScale = LocalConfiguration.current.fontScale
                val columns = if (statusBelowName(fontScale)) 2 else 4
                for (row in coreRows(cores.size, columns)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        for (index in row) {
                            CoreUsage(
                                index = index,
                                percent = cores[index],
                                locale = locale,
                                modifier = Modifier.weight(1f)
                            )
                        }
                        repeat(columns - row.size) {
                            Spacer(modifier = Modifier.weight(1f))
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun CoreUsage(index: Int, percent: Double, locale: Locale, modifier: Modifier = Modifier) {
    Column(modifier = modifier, verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Text(
            text = stringResource(R.string.usage_core_label, index),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
        Text(
            text = stringResource(
                R.string.usage_percent,
                formatNumber(percent, locale)
            ),
            style = MaterialTheme.typography.bodySmall
        )
        UsageProgress(percent, thickness = 4.dp)
    }
}

@Composable
internal fun UsageProgress(
    percent: Double?,
    modifier: Modifier = Modifier,
    thickness: Dp = 6.dp
) {
    if (percent != null) {
        LinearProgressIndicator(
            progress = { (percent / 100.0).coerceIn(0.0, 1.0).toFloat() },
            modifier = modifier.fillMaxWidth().height(thickness),
            color = MaterialTheme.colorScheme.primary,
            trackColor = MaterialTheme.colorScheme.surfaceVariant,
            strokeCap = StrokeCap.Round,
            gapSize = 0.dp,
            drawStopIndicator = {}
        )
    }
}

@Composable
private fun RamSection(memory: MemoryUsage?, maximum: Maximum?, locale: Locale) {
    Column(
        modifier = Modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        SectionTitle(text = stringResource(R.string.usage_ram_label))
        RoostCard {
            Column(
                modifier = Modifier.fillMaxWidth(),
                verticalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                if (memory != null) {
                    UsageMetricRow(
                        label = stringResource(R.string.usage_ram_used_total_label),
                        value = stringResource(
                            R.string.usage_ram_amount,
                            formatGb(memory.usedMb.toDouble(), locale),
                            formatGb(memory.totalMb.toDouble(), locale)
                        )
                    )
                    if (memory.totalMb > 0) {
                        val percent = memory.usedMb.toDouble() / memory.totalMb.toDouble() * 100.0
                        UsageProgress(percent)
                        Text(
                            text = stringResource(
                                R.string.usage_ram_percent,
                                formatNumber(percent, locale)
                            ),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                    } else {
                        Text(
                            text = noDataText(R.string.usage_ram_usage_label),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                    }
                    MaximumText(
                        maximum = maximum?.let { it.copy(value = it.value / 1024.0) },
                        format = R.string.usage_gigabytes,
                        locale = locale
                    )
                } else {
                    Text(
                        text = noDataText(R.string.usage_ram_label),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
            }
        }
    }
}

@Composable
private fun PowerSection(usage: Usage, locale: Locale) {
    val cpuWatts = usage.cpu?.watts
    val plug = usage.plug
    val maxima = usage.maxima
    Column(
        modifier = Modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        SectionTitle(text = stringResource(R.string.usage_power))
        RoostCard {
            Column(
                modifier = Modifier.fillMaxWidth(),
                verticalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                if (plug != null) {
                    val plugWatts = plug.watts
                    UsageMetricRow(
                        label = stringResource(R.string.usage_plug_power_label),
                        value = plugWatts?.let {
                            stringResource(R.string.usage_watts, formatNumber(it, locale))
                        }
                    )
                    if (plugWatts == null) {
                        Text(
                            text = noDataText(R.string.usage_plug_power_label),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                    }
                    MaximumText(maxima?.plugWatts, R.string.usage_watts, locale)
                }
                if (cpuWatts != null) {
                    Text(
                        text = stringResource(
                            R.string.usage_cpu_power,
                            formatNumber(cpuWatts, locale)
                        ),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                    MaximumText(maxima?.cpuWatts, R.string.usage_watts, locale)
                } else {
                    Text(
                        text = noDataText(R.string.usage_cpu_power_label),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
                GpuPowerRows(usage.gpuCards(), maxima, locale)
                if (plug?.watts == null) {
                    Text(
                        text = stringResource(R.string.usage_power_warning),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
            }
        }
    }
}

@Composable
private fun TokensSection(
    tokens: TokenTable,
    modelSpeed: ModelSpeed?,
    maximumSpeed: Maximum?,
    period: UsagePeriod,
    onPeriodChange: (UsagePeriod) -> Unit,
    locale: Locale,
    botLabels: Map<String, String>
) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        SectionTitle(text = stringResource(R.string.usage_tokens))
        RoostCard {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (modelSpeed != null) {
                    val phase = modelSpeed.phase()
                    val programName = modelSpeed.program ?: stringResource(R.string.usage_model_server)
                    val speedText = when (phase) {
                        SpeedPhase.WRITING -> {
                            val output = modelSpeed.outputPerSecond
                            if (output == null) {
                                noDataText(R.string.usage_speed_label)
                            } else {
                                stringResource(R.string.usage_speed_writing, formatNumber(output, locale))
                            }
                        }
                        SpeedPhase.READING -> stringResource(R.string.usage_speed_reading)
                        SpeedPhase.IDLE -> stringResource(R.string.usage_speed_idle)
                        SpeedPhase.NOT_REPORTED -> stringResource(
                            R.string.usage_speed_not_reported,
                            programName
                        )
                        SpeedPhase.UNKNOWN -> noDataText(R.string.usage_speed_label)
                    }
                    Text(
                        text = speedText,
                        style = MaterialTheme.typography.titleLarge,
                        color = MaterialTheme.colorScheme.onSurface
                    )
                    MaximumText(maximumSpeed, R.string.usage_tokens_per_second, locale)
                    val program = modelSpeed.program
                    if (program != null) {
                        Text(
                            text = stringResource(R.string.usage_model_program, program),
                            style = MaterialTheme.typography.bodySmall
                        )
                    }
                    val input = modelSpeed.inputPerSecond
                    if (phase == SpeedPhase.WRITING && input != null) {
                        Text(
                            text = stringResource(R.string.usage_speed_input, formatNumber(input, locale)),
                            style = MaterialTheme.typography.bodySmall
                        )
                    }
                }
                val periods = tokens.periods()
                val effectivePeriod = if (period in periods) period else periods.last()
                UsagePeriodSwitch(
                    periods = periods,
                    selected = effectivePeriod,
                    onPeriodChange = onPeriodChange
                )
                if (effectivePeriod == UsagePeriod.ALL_TIME) {
                    val allTimeSince = tokens.allTimeSince
                    if (allTimeSince != null) {
                        Text(
                            text = stringResource(
                                R.string.usage_all_time_since,
                                formatDate(allTimeSince, locale, ZoneId.systemDefault())
                            ),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                    }
                }
                val bots = tokens.rows(effectivePeriod)
                if (bots.any { it.output != null }) {
                    Text(
                        text = stringResource(
                            R.string.usage_total_output,
                            compactCount(bots.totalOutput(), locale)
                        ),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                } else {
                    Text(text = noDataText(R.string.usage_tokens))
                }
                for ((index, bot) in bots.withIndex()) {
                    if (index > 0) {
                        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                    }
                    val botLabel = botLabels[bot.bot] ?: bot.bot
                    if (bot.input == null && bot.output == null && bot.cached == null) {
                        UsageBotRow(
                            name = botLabel,
                            value = null,
                            details = listOf(stringResource(R.string.usage_no_data_named, botLabel))
                        )
                    } else {
                        val details = mutableListOf<String>()
                        if (bot.output == null) {
                            details += noDataText(R.string.usage_output_label)
                        }
                        details += tokenCount(
                            value = bot.input,
                            label = R.string.usage_input_label,
                            format = R.string.usage_bot_input,
                            locale = locale
                        )
                        details += tokenCount(
                            value = bot.cached,
                            label = R.string.usage_cached_label,
                            format = R.string.usage_bot_cached,
                            locale = locale
                        )
                        UsageBotRow(
                            name = botLabel,
                            value = bot.output?.let { compactCount(it, locale) },
                            details = details
                        )
                    }
                }
                if (effectivePeriod != UsagePeriod.ALL_TIME) {
                    Text(
                        text = stringResource(R.string.usage_tokens_warning),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
            }
        }
    }
}

@Composable
private fun ResponseStatsSection(
    stats: ResponseStats?,
    period: UsagePeriod,
    locale: Locale,
    botLabels: Map<String, String>
) {
    if (stats == null) return
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        SectionTitle(text = stringResource(R.string.usage_response_stats))
        RoostCard {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                for (metric in speedMetrics(stats)) {
                    Text(
                        text = stringResource(metric.text, formatNumber(metric.value, locale)),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
                if (stats.hourly.isNotEmpty()) {
                    Text(
                        text = stringResource(R.string.usage_hourly_speed),
                        style = MaterialTheme.typography.titleSmall
                    )
                    HourlySpeedChart(stats.hourly, locale)
                }
                val responsePeriod = stats.period(period)
                if (responsePeriod != null) {
                    for (metric in responseMetrics(stats, period)) {
                        Text(
                            text = stringResource(metric.text, formatNumber(metric.value, locale)),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                    }
                    val since = responseSinceText(responsePeriod.since, locale, ZoneId.systemDefault())
                    if (since != null) {
                        Text(
                            text = stringResource(R.string.usage_response_since, since),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                    }
                    val bots = responsePeriod.bots.filter { it.bot != null }
                    if (bots.isNotEmpty()) {
                        Text(
                            text = stringResource(R.string.usage_response_bots),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                        for ((index, bot) in bots.withIndex()) {
                            if (index > 0) {
                                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                            }
                            val name = bot.bot ?: continue
                            val details = mutableListOf<String>()
                            bot.responseCount?.let {
                                details += stringResource(R.string.usage_bot_response_count, it)
                            }
                            bot.tokensPerResponse?.let {
                                details += stringResource(
                                    R.string.usage_bot_tokens_per_response,
                                    formatNumber(it, locale)
                                )
                            }
                            UsageBotRow(
                                name = botLabels[name] ?: name,
                                value = bot.outputTokens?.let { compactCount(it, locale) },
                                details = details
                            )
                        }
                    }
                }
            }
        }
    }
}

private fun formatMoment(epochSeconds: Long, locale: Locale): String =
    formatDateTimeText(epochSeconds, locale, ZoneId.systemDefault())

/** The highest value since the last reset and when it was measured; nothing before the first one. */
@Composable
internal fun MaximumText(maximum: Maximum?, format: Int, locale: Locale) {
    if (maximum == null) return
    Text(
        text = stringResource(
            R.string.usage_maximum,
            stringResource(format, formatNumber(maximum.value, locale)),
            formatMoment(maximum.time, locale)
        ),
        style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant
    )
}

@Composable
internal fun noDataText(label: Int): String =
    stringResource(R.string.usage_no_data_named, stringResource(label))

@Composable
private fun tokenCount(
    value: Long?,
    label: Int,
    format: Int,
    locale: Locale
): String {
    if (value == null) return noDataText(label)
    return stringResource(format, compactCount(value, locale))
}

private fun usageErrorText(error: StatusError): Int = when (error) {
    StatusError.OFFLINE -> R.string.offline
    StatusError.UNPAIRED -> R.string.status_unpaired
    StatusError.SERVER -> R.string.status_server
}
