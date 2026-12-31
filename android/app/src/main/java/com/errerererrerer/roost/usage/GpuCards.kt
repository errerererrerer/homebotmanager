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
        Column(
            modifier = Modifier.fillMaxWidth(),
            verticalArrangement = Arrangement.spacedBy(4.dp)
        ) {
            val fallbackName = stringResource(R.string.usage_gpu_label)
            val name = card.name ?: fallbackName
            val title = if (numbered) {
                stringResource(R.string.usage_gpu_numbered, index + 1, name)
            } else {
                name
            }
            Text(text = title, style = MaterialTheme.typography.titleSmall)
            if (!card.hasData()) {
                Text(text = stringResource(R.string.usage_no_data))
            } else {
                GpuCardData(card, locale)
            }
        }
    }
}

@Composable
private fun GpuCardData(card: GpuUsage, locale: Locale) {
    val percent = card.percent
    if (percent != null) {
        Text(text = stringResource(R.string.usage_gpu_percent, formatNumber(percent, locale)))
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
            )
        )
        total != null -> Text(
            text = stringResource(R.string.usage_gpu_memory_total, formatGb(total, locale))
        )
    }

    val temperature = card.temperatureC
    if (temperature != null) {
        Text(text = stringResource(R.string.usage_gpu_temperature, formatNumber(temperature, locale)))
    }

    val watts = card.watts
    val limit = card.limitWatts
    when {
        watts != null && limit != null -> Text(
            text = stringResource(
                R.string.usage_gpu_power,
                formatNumber(watts, locale),
                formatNumber(limit, locale)
            )
        )
        watts != null -> Text(
            text = stringResource(R.string.usage_gpu_watts, formatNumber(watts, locale))
        )
    }
}
