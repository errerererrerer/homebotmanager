package com.errerererrerer.roost.status

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Card
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import com.errerererrerer.roost.R

@Composable
fun PlanProgressCard(progress: PlanProgress, modifier: Modifier = Modifier) {
    Column(
        modifier = modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        Text(text = planNowText(progress), style = MaterialTheme.typography.bodyMedium)
        val order = progress.order
        if (order != null) {
            PlanOrderCard(order)
        }
        progress.waiting.forEach { waiting ->
            PlanWaitingRow(waiting)
        }
    }
}

@Composable
private fun planNowText(progress: PlanProgress): String {
    val group = runningGroup(progress)
    if (group != null) {
        val step = groupStepText(group.step)?.let { stringResource(it) }
        if (step != null) {
            val round = group.round
            return if (round != null && round > 0) {
                stringResource(R.string.plan_now_group_round, group.id, step, round)
            } else {
                stringResource(R.string.plan_now_group, group.id, step)
            }
        }
    }
    return if (progress.order?.state == "running") {
        stringResource(R.string.plan_now_plan)
    } else {
        stringResource(R.string.plan_now_idle)
    }
}

@Composable
private fun PlanOrderCard(order: PlanOrder) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            Text(text = order.plan, style = MaterialTheme.typography.titleMedium)
            val hasGroupStates = order.groups.any { it.state != null }
            if (hasGroupStates) {
                orderResultText(order.state)?.let { result ->
                    Text(text = stringResource(result), style = MaterialTheme.typography.bodySmall)
                }
                LinearProgressIndicator(
                    progress = { planFraction(order) },
                    modifier = Modifier.fillMaxWidth()
                )
                Text(
                    text = stringResource(
                        R.string.plan_groups_done,
                        doneGroups(order),
                        order.groups.size
                    ),
                    style = MaterialTheme.typography.bodySmall
                )
            }
            order.groups.forEach { group ->
                PlanGroupRow(group)
            }
        }
    }
}

@Composable
private fun PlanGroupRow(group: PlanGroup) {
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text(text = group.id, style = MaterialTheme.typography.labelSmall)
                Text(text = group.title, style = MaterialTheme.typography.bodyMedium)
            }
            val stateResource = groupStateText(group.state)
            if (stateResource != null) {
                Text(
                    text = stringResource(stateResource),
                    color = when (group.state) {
                        "done" -> MaterialTheme.colorScheme.primary
                        "running" -> MaterialTheme.colorScheme.tertiary
                        "rejected", "stopped" -> MaterialTheme.colorScheme.error
                        else -> MaterialTheme.colorScheme.onSurfaceVariant
                    },
                    style = MaterialTheme.typography.bodySmall
                )
            }
        }
        if (group.state == "running") {
            PlanGroupProgress(group)
        }
    }
}

@Composable
private fun PlanGroupProgress(group: PlanGroup) {
    val step = groupStepText(group.step)?.let { stringResource(it) }
    val minutes = elapsedMinutes(group)
    if (step != null && minutes != null) {
        Text(
            text = stringResource(R.string.plan_step_minutes, step, minutes),
            style = MaterialTheme.typography.bodySmall
        )
    } else if (step != null) {
        Text(text = step, style = MaterialTheme.typography.bodySmall)
    }
    val round = group.round
    if (round != null) {
        Text(
            text = stringResource(R.string.plan_round, round),
            style = MaterialTheme.typography.bodySmall
        )
    }
}

@Composable
private fun PlanWaitingRow(waiting: WaitingOrder) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Text(
            text = waiting.plan,
            modifier = Modifier.weight(1f),
            style = MaterialTheme.typography.bodyMedium
        )
        val reason = if (waiting.reason == "approval") {
            R.string.plan_waiting_approval
        } else {
            R.string.plan_waiting_queue
        }
        Text(
            text = stringResource(reason),
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.bodySmall
        )
    }
}
