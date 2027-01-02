package com.errerererrerer.roost.status

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.errerererrerer.roost.R
import com.errerererrerer.roost.theme.RoostCard
import com.errerererrerer.roost.theme.SecondaryButton
import com.errerererrerer.roost.theme.SectionTitle
import com.errerererrerer.roost.theme.StateLabel

@Composable
fun StatusScreen(
    viewModel: StatusViewModel,
    planRepo: String?,
    onPlanRepo: (String?) -> Unit,
    onPairAgain: () -> Unit,
    onOpenHistory: () -> Unit,
    onOpenCommits: () -> Unit,
    steerControls: @Composable (order: String) -> Unit,
    modeCard: @Composable (currentMode: String, models: List<ModelInfo>, readOnly: Boolean) -> Unit,
    modifier: Modifier = Modifier
) {
    val state by viewModel.state.collectAsStateWithLifecycle()

    LazyColumn(
        modifier = modifier.fillMaxSize().padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        val status = state.status
        val progress = status?.let { visiblePlan(it) }
        if (status?.approvals == true) {
            item {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    SectionTitle(text = stringResource(R.string.status_plan))
                    RepoFilter(status.repos, planRepo, onPlanRepo)
                    if (progress != null) {
                        val orderRepo = progress.order?.repo
                        if (orderRepo != null && planRepo == null && status.repos.size > 1) {
                            Text(
                                text = stringResource(R.string.repo_of_plan, orderRepo),
                                style = MaterialTheme.typography.bodyMedium
                            )
                        }
                        PlanProgressCard(
                            progress,
                            requestTime = status.requestTime,
                            showEstimates = true
                        )
                        progress.order?.takeIf { it.state == "running" }?.let { steerControls(it.id) }
                    } else {
                        RoostCard {
                            Text(
                                text = if (status.queueHeld) {
                                    stringResource(R.string.queue_held)
                                } else {
                                    stringResource(R.string.queue_not_held)
                                }
                            )
                            Text(
                                text = when (status.groupRunning) {
                                    true -> stringResource(R.string.group_running)
                                    false -> stringResource(R.string.group_stopped)
                                    null -> stringResource(R.string.group_unknown)
                                }
                            )
                        }
                    }
                }
            }
            if (progress != null && status.queueHeld) {
                item { Text(text = stringResource(R.string.queue_held)) }
            }
            item {
                SecondaryButton(
                    text = stringResource(R.string.plan_history_open),
                    onClick = onOpenHistory
                )
            }
        }
        if (status != null) {
            item {
                SecondaryButton(
                    text = stringResource(R.string.commits_title),
                    onClick = onOpenCommits
                )
            }
        }
        if (state.loading && status == null) {
            item { CircularProgressIndicator() }
        }
        if (status != null) {
            if (status.bots.isNotEmpty()) {
                item {
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        SectionTitle(text = stringResource(R.string.status_bots))
                        RoostCard {
                            status.bots.forEachIndexed { index, bot ->
                                if (index > 0) {
                                    HorizontalDivider(
                                        color = MaterialTheme.colorScheme.outlineVariant
                                    )
                                }
                                BotRow(bot)
                            }
                        }
                    }
                }
            }
            if (status.models.isNotEmpty()) {
                item {
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        SectionTitle(text = stringResource(R.string.status_models))
                        RoostCard(modifier = Modifier.fillMaxWidth()) {
                            modeCard(status.mode, status.models, true)
                        }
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
            SecondaryButton(
                text = stringResource(R.string.refresh),
                onClick = viewModel::refresh
            )
        }
    }
}

@Composable
private fun BotRow(bot: BotInfo) {
    val fontScale = LocalConfiguration.current.fontScale
    val stateBelowName = statusBelowName(fontScale)
    Column(
        modifier = Modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(4.dp)
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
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
            if (!stateBelowName) {
                StateLabel(
                    text = botStateText(bot.state),
                    color = stateRoleColor(botStateColorRole(bot.state))
                )
            }
        }
        if (stateBelowName) {
            StateLabel(
                text = botStateText(bot.state),
                color = stateRoleColor(botStateColorRole(bot.state))
            )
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
