package com.errerererrerer.roost.usage

import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.PrimaryScrollableTabRow
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.errerererrerer.roost.R
import com.errerererrerer.roost.status.StatusError
import java.util.Locale

private enum class UsagePeriod {
    TODAY,
    WEEK,
    MONTH
}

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
        Text(
            text = stringResource(R.string.usage_title),
            style = MaterialTheme.typography.headlineSmall
        )
        if (state.loading && state.usage == null) {
            CircularProgressIndicator()
        }
        val usage = state.usage
        if (usage != null) {
            CpuSection(usage.cpu, usage.cpuTemperatureC, locale)
            HardwareSection(usage.memory, usage.gpu, locale)
            PowerSection(usage.cpu?.watts, usage.gpu, usage.plug, locale)
            TokensSection(
                tokens = usage.tokens,
                modelSpeed = usage.modelSpeed,
                period = period.value,
                onPeriodChange = { period.value = it },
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
                    Button(onClick = onPairAgain) {
                        Text(text = stringResource(R.string.pair))
                    }
                }
            }
        }
        Button(onClick = viewModel::refresh) {
            Text(text = stringResource(R.string.refresh))
        }
    }
}

@Composable
private fun CpuSection(cpu: CpuUsage?, temperatureC: Double?, locale: Locale) {
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(
            text = stringResource(R.string.usage_cpu),
            style = MaterialTheme.typography.titleMedium
        )
        val percent = cpu?.percent
        if (percent != null) {
            Text(text = stringResource(R.string.usage_cpu_total, formatNumber(percent, locale)))
            UsageProgress(percent)
        } else {
            Text(text = noDataText(R.string.usage_cpu))
        }
        val temperature = temperatureC
        if (temperature != null) {
            Text(text = stringResource(R.string.usage_cpu_temperature, formatNumber(temperature, locale)))
        } else {
            Text(text = noDataText(R.string.usage_cpu_temperature_label))
        }
        val cores = cpu?.cores.orEmpty()
        val half = (cores.size + 1) / 2
        for (row in 0 until half) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                CoreUsage(
                    index = row,
                    percent = cores[row],
                    locale = locale,
                    modifier = Modifier.weight(1f)
                )
                val right = row + half
                if (right < cores.size) {
                    CoreUsage(
                        index = right,
                        percent = cores[right],
                        locale = locale,
                        modifier = Modifier.weight(1f)
                    )
                } else {
                    Spacer(modifier = Modifier.weight(1f))
                }
            }
        }
    }
}

@Composable
private fun CoreUsage(index: Int, percent: Double, locale: Locale, modifier: Modifier = Modifier) {
    Column(modifier = modifier, verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Text(
            text = stringResource(R.string.usage_core, index, formatNumber(percent, locale)),
            style = MaterialTheme.typography.bodySmall
        )
        UsageProgress(percent)
    }
}

@Composable
private fun UsageProgress(percent: Double?, modifier: Modifier = Modifier) {
    if (percent != null) {
        LinearProgressIndicator(
            progress = { (percent / 100.0).coerceIn(0.0, 1.0).toFloat() },
            modifier = modifier.fillMaxWidth().height(4.dp)
        )
    }
}

@Composable
private fun HardwareSection(memory: MemoryUsage?, gpu: GpuUsage?, locale: Locale) {
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(
            text = stringResource(R.string.usage_hardware),
            style = MaterialTheme.typography.titleMedium
        )
        if (memory != null) {
            val percent = if (memory.totalMb > 0) {
                memory.usedMb.toDouble() / memory.totalMb.toDouble()
            } else {
                null
            }
            Text(
                text = stringResource(
                    R.string.usage_ram,
                    formatGb(memory.usedMb.toDouble(), locale),
                    formatGb(memory.totalMb.toDouble(), locale)
                )
            )
            if (percent != null) {
                Text(text = stringResource(R.string.usage_ram_percent, formatNumber(percent * 100.0, locale)))
                UsageProgress(percent * 100.0)
            } else {
                Text(text = noDataText(R.string.usage_ram_usage_label))
            }
        } else {
            Text(text = noDataText(R.string.usage_ram_label))
        }
        if (gpu != null) {
            Text(
                text = gpu.name ?: noDataText(R.string.usage_gpu_label),
                style = MaterialTheme.typography.titleSmall
            )
            val percent = gpu.percent
            if (percent != null) {
                Text(text = stringResource(R.string.usage_gpu_percent, formatNumber(percent, locale)))
                UsageProgress(percent)
            } else {
                Text(text = noDataText(R.string.usage_gpu_usage_label))
            }
            val used = gpu.memoryUsedMb
            val total = gpu.memoryTotalMb
            if (used != null && total != null) {
                Text(
                    text = stringResource(R.string.usage_gpu_memory, formatGb(used, locale), formatGb(total, locale))
                )
            } else {
                Text(text = noDataText(R.string.usage_gpu_memory_label))
            }
            val temperature = gpu.temperatureC
            if (temperature != null) {
                Text(text = stringResource(R.string.usage_gpu_temperature, formatNumber(temperature, locale)))
            } else {
                Text(text = noDataText(R.string.usage_gpu_temperature_label))
            }
        } else {
            Text(text = noDataText(R.string.usage_gpu_label))
        }
    }
}

@Composable
private fun PowerSection(cpuWatts: Double?, gpu: GpuUsage?, plug: PlugUsage?, locale: Locale) {
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(
            text = stringResource(R.string.usage_power),
            style = MaterialTheme.typography.titleMedium
        )
        if (plug != null) {
            val plugWatts = plug.watts
            val plugText = if (plugWatts != null) {
                stringResource(R.string.usage_plug_power, formatNumber(plugWatts, locale))
            } else {
                noDataText(R.string.usage_plug_power_label)
            }
            Text(
                text = plugText,
                style = MaterialTheme.typography.titleMedium,
                color = MaterialTheme.colorScheme.primary
            )
        }
        val gpuWatts = gpu?.watts
        val gpuLimit = gpu?.limitWatts
        if (gpuWatts != null && gpuLimit != null) {
            Text(
                text = stringResource(
                    R.string.usage_gpu_power,
                    formatNumber(gpuWatts, locale),
                    formatNumber(gpuLimit, locale)
                )
            )
        } else {
            Text(text = noDataText(R.string.usage_gpu_power_label))
        }
        if (cpuWatts != null) {
            Text(text = stringResource(R.string.usage_cpu_power, formatNumber(cpuWatts, locale)))
        } else {
            Text(text = noDataText(R.string.usage_cpu_power_label))
        }
        if (plug?.watts == null) {
            Text(
                text = stringResource(R.string.usage_power_warning),
                style = MaterialTheme.typography.bodySmall
            )
        }
    }
}

@Composable
private fun TokensSection(
    tokens: TokenTable,
    modelSpeed: ModelSpeed?,
    period: UsagePeriod,
    onPeriodChange: (UsagePeriod) -> Unit,
    locale: Locale,
    botLabels: Map<String, String>
) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(
            text = stringResource(R.string.usage_tokens),
            style = MaterialTheme.typography.titleMedium
        )
        if (modelSpeed != null) {
            val phase = modelSpeed.phase()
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
                SpeedPhase.UNKNOWN -> noDataText(R.string.usage_speed_label)
            }
            Text(
                text = speedText,
                style = MaterialTheme.typography.titleMedium,
                color = MaterialTheme.colorScheme.primary
            )
            val input = modelSpeed.inputPerSecond
            if (phase == SpeedPhase.WRITING && input != null) {
                Text(
                    text = stringResource(R.string.usage_speed_input, formatNumber(input, locale)),
                    style = MaterialTheme.typography.bodySmall
                )
            }
        }
        val hasMonth = tokens.month != null
        val effectivePeriod = if (period == UsagePeriod.MONTH && !hasMonth) {
            UsagePeriod.WEEK
        } else {
            period
        }
        PrimaryScrollableTabRow(
            selectedTabIndex = when (effectivePeriod) {
                UsagePeriod.TODAY -> 0
                UsagePeriod.WEEK -> 1
                UsagePeriod.MONTH -> 2
            }
        ) {
            Tab(
                selected = effectivePeriod == UsagePeriod.TODAY,
                onClick = { onPeriodChange(UsagePeriod.TODAY) },
                text = { Text(text = stringResource(R.string.usage_today)) }
            )
            Tab(
                selected = effectivePeriod == UsagePeriod.WEEK,
                onClick = { onPeriodChange(UsagePeriod.WEEK) },
                text = { Text(text = stringResource(R.string.usage_week)) }
            )
            if (hasMonth) {
                Tab(
                    selected = effectivePeriod == UsagePeriod.MONTH,
                    onClick = { onPeriodChange(UsagePeriod.MONTH) },
                    text = { Text(text = stringResource(R.string.usage_month)) }
                )
            }
        }
        val bots = when (effectivePeriod) {
            UsagePeriod.TODAY -> tokens.today
            UsagePeriod.WEEK -> tokens.week
            UsagePeriod.MONTH -> tokens.month.orEmpty()
        }
        if (bots.any { it.output != null }) {
            Text(
                text = stringResource(
                    R.string.usage_total_output,
                    compactCount(bots.totalOutput(), locale)
                )
            )
        } else {
            Text(text = noDataText(R.string.usage_tokens))
        }
        for (bot in bots) {
            val botLabel = botLabels[bot.bot] ?: bot.bot
            Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(text = botLabel, style = MaterialTheme.typography.titleSmall)
                if (bot.input == null && bot.output == null && bot.cached == null) {
                    Text(
                        text = stringResource(R.string.usage_no_data_named, botLabel),
                        style = MaterialTheme.typography.bodySmall
                    )
                } else {
                    Text(
                        text = tokenCount(
                            value = bot.output,
                            label = R.string.usage_output_label,
                            format = R.string.usage_bot_output,
                            locale = locale
                        ),
                        style = MaterialTheme.typography.titleMedium,
                        color = MaterialTheme.colorScheme.primary
                    )
                    Text(
                        text = tokenCount(
                            value = bot.input,
                            label = R.string.usage_input_label,
                            format = R.string.usage_bot_input,
                            locale = locale
                        ),
                        style = MaterialTheme.typography.bodySmall
                    )
                    Text(
                        text = tokenCount(
                            value = bot.cached,
                            label = R.string.usage_cached_label,
                            format = R.string.usage_bot_cached,
                            locale = locale
                        ),
                        style = MaterialTheme.typography.bodySmall
                    )
                }
            }
        }
        Text(
            text = stringResource(R.string.usage_tokens_warning),
            style = MaterialTheme.typography.bodySmall
        )
    }
}

@Composable
private fun noDataText(label: Int): String =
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
