package com.errerererrerer.roost.usage

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import com.errerererrerer.roost.R
import com.errerererrerer.roost.theme.RoostCard
import com.errerererrerer.roost.theme.SectionTitle
import java.util.Locale

@Composable
fun GpuCards(cards: List<GpuUsage>?, locale: Locale) {
    if (cards == null) {
        Text(text = noDataText(R.string.usage_gpu_label))
        return
    }
    if (cards.isEmpty()) return

    val numbered = cards.size > 1
    for ((index, card) in cards.withIndex()) {
        val fallbackName = stringResource(R.string.usage_gpu_label)
        val name = card.name ?: fallbackName
        val title = if (numbered) {
            stringResource(R.string.usage_gpu_numbered, index + 1, name)
        } else {
            name
        }
        Column(
            modifier = Modifier.fillMaxWidth(),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            SectionTitle(text = title)
            RoostCard {
                if (card.experimental) {
                    Text(
                        text = stringResource(R.string.usage_gpu_experimental),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
                if (!card.hasData()) {
                    Text(
                        text = stringResource(R.string.usage_no_data),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                } else {
                    GpuCardData(card, locale)
                }
            }
        }
    }
}

@Composable
private fun GpuCardData(card: GpuUsage, locale: Locale) {
    val percent = card.percent
    if (percent != null) {
        UsageMetricRow(
            label = stringResource(R.string.usage_gpu_usage_label),
            value = stringResource(
                R.string.usage_percent,
                formatNumber(percent, locale)
            )
        )
        UsageProgress(percent)
    }

    val used = card.memoryUsedMb
    val total = card.memoryTotalMb
    when {
        used != null && total != null -> Text(
            text = stringResource(
                R.string.usage_gpu_memory,
                formatGb(used, locale),
                formatGb(total, locale)
            ),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
        total != null -> Text(
            text = stringResource(R.string.usage_gpu_memory_total, formatGb(total, locale)),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
    }

    val temperature = card.temperatureC
    if (temperature != null) {
        Text(
            text = stringResource(
                R.string.usage_gpu_temperature,
                formatNumber(temperature, locale)
            ),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
    }

    val watts = card.watts
    val limit = card.limitWatts
    when {
        watts != null && limit != null -> Text(
            text = stringResource(
                R.string.usage_gpu_power,
                formatNumber(watts, locale),
                formatNumber(limit, locale)
            ),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
        watts != null -> Text(
            text = stringResource(R.string.usage_gpu_watts, formatNumber(watts, locale)),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
    }
}
