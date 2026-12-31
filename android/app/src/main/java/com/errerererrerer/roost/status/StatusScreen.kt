package com.errerererrerer.roost.status

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.errerererrerer.roost.R

@Composable
fun StatusScreen(
    viewModel: StatusViewModel,
    onPairAgain: () -> Unit,
    onOpenHistory: () -> Unit,
    modeCard: @Composable (currentMode: String, models: List<ModelInfo>) -> Unit = { _, _ -> },
    modifier: Modifier = Modifier
) {
    val state by viewModel.state.collectAsStateWithLifecycle()

    LazyColumn(
        modifier = modifier.fillMaxSize().padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        val status = state.status
        val progress = status?.let { visiblePlan(it) }
        if (progress != null) {
            item { PlanProgressCard(progress, requestTime = status.requestTime, showEstimates = true) }
        }
        if (status?.approvals == true) {
            item {
                Button(onClick = onOpenHistory, modifier = Modifier.fillMaxWidth()) {
                    Text(text = stringResource(R.string.plan_history_open))
                }
            }
        }
        if (state.loading && status == null) {
            item { CircularProgressIndicator() }
        }
        if (status != null) {
            if (status.models.isNotEmpty()) {
                if (status.mode == "mixed") {
                    item {
                        Text(
                            text = stringResource(R.string.model_mixed),
                            style = MaterialTheme.typography.titleMedium
                        )
                    }
                }
                item { modeCard(status.mode, status.models) }
            }
            items(status.bots) { bot ->
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Column(
                        modifier = Modifier.weight(1f),
                        verticalArrangement = Arrangement.spacedBy(4.dp)
                    ) {
                        Text(
                            text = bot.label?.ifEmpty { bot.name } ?: bot.name,
                            style = MaterialTheme.typography.titleMedium
                        )
                        val tasks = bot.tasks
                        if (tasks != null && tasks > 0) {
                            Text(text = stringResource(R.string.bot_tasks, tasks))
                        }
                    }
                    Text(
                        text = botStateText(bot.state),
                        color = when (bot.state) {
                            "running" -> MaterialTheme.colorScheme.primary
                            "unresponsive" -> MaterialTheme.colorScheme.error
                            else -> MaterialTheme.colorScheme.onSurfaceVariant
                        }
                    )
                }
            }
            if (status.approvals) {
                if (progress == null) {
                    item {
                        Text(
                            text = if (status.queueHeld) {
                                stringResource(R.string.queue_held)
                            } else {
                                stringResource(R.string.queue_not_held)
                            }
                        )
                    }
                    item {
                        Text(
                            text = when (status.groupRunning) {
                                true -> stringResource(R.string.group_running)
                                false -> stringResource(R.string.group_stopped)
                                null -> stringResource(R.string.group_unknown)
                            }
                        )
                    }
                } else if (status.queueHeld) {
                    item {
                        Text(text = stringResource(R.string.queue_held))
                    }
                }
            }
        }
        val error = state.error
        if (error != null) {
            item {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        text = stringResource(errorText(error)),
                        color = MaterialTheme.colorScheme.error
                    )
                    if (error == StatusError.UNPAIRED) {
                        Button(onClick = onPairAgain) {
                            Text(text = stringResource(R.string.pair))
                        }
                    }
                }
            }
        }
        item {
            Button(onClick = viewModel::refresh) {
                Text(text = stringResource(R.string.refresh))
            }
        }
    }
}

@Composable
private fun botStateText(state: String): String = when (state) {
    "running" -> stringResource(R.string.bot_running)
    "stopped" -> stringResource(R.string.bot_stopped)
    "unresponsive" -> stringResource(R.string.bot_unresponsive)
    else -> state
}

private fun errorText(error: StatusError): Int = when (error) {
    StatusError.OFFLINE -> R.string.offline
    StatusError.UNPAIRED -> R.string.status_unpaired
    StatusError.SERVER -> R.string.status_server
}
