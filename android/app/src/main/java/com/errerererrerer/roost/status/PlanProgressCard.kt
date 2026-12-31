package com.errerererrerer.roost.status

import android.os.SystemClock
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
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import com.errerererrerer.roost.R
import com.errerererrerer.roost.durationParts
import com.errerererrerer.roost.formatDateText
import com.errerererrerer.roost.formatTimeText
import java.time.ZoneId
import kotlinx.coroutines.delay

@Composable
fun PlanProgressCard(
    progress: PlanProgress,
    requestTime: Long? = null,
    modifier: Modifier = Modifier
) {
    val responseElapsedRealtime = remember(progress, requestTime) {
        SystemClock.elapsedRealtime()
    }
    var elapsedSinceResponseSeconds by remember(responseElapsedRealtime) {
        mutableLongStateOf(0L)
    }
    LaunchedEffect(responseElapsedRealtime) {
        while (true) {
            delay(1000L)
            elapsedSinceResponseSeconds =
                ((SystemClock.elapsedRealtime() - responseElapsedRealtime) / 1000L)
                    .coerceAtLeast(0L)
        }
    }
    Column(
        modifier = modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        Text(text = planNowText(progress), style = MaterialTheme.typography.bodyMedium)
        val order = progress.order
        if (order != null) {
            PlanOrderCard(order, requestTime, elapsedSinceResponseSeconds)
        }
        progress.waiting.forEach { waiting ->
            PlanWaitingRow(waiting)
        }
    }
}

@Composable
private fun planNowText(progress: PlanProgress): String {
    val group = runningGroup(progress)
    val order = progress.order
    if (group != null && order != null) {
        val step = groupStepText(group.step)?.let { stringResource(it) }
        if (step != null) {
            val round = group.round
            val label = planNowGroupLabel(group, order)
            return if (round != null && round > 0) {
                stringResource(R.string.plan_now_group_round, label, step, round)
            } else {
                stringResource(R.string.plan_now_group, label, step)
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
private fun PlanOrderCard(
    order: PlanOrder,
    requestTime: Long?,
    elapsedSinceResponseSeconds: Long
) {
    val locale = LocalConfiguration.current.locales[0]
    val zone = ZoneId.systemDefault()
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = planDisplayName(order),
                    modifier = Modifier.weight(1f),
                    style = MaterialTheme.typography.titleMedium
                )
                if (!order.name.isNullOrEmpty()) {
                    order.started?.let { started ->
                        Text(
                            text = formatDateText(started, locale, zone),
                            style = MaterialTheme.typography.bodySmall
                        )
                    }
                }
            }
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
            val dateMarkers = planDateMarkers(order, locale, zone).associateBy { it.groupIndex }
            order.groups.forEachIndexed { index, group ->
                dateMarkers[index]?.let { marker ->
                    Text(text = marker.date, style = MaterialTheme.typography.labelSmall)
                }
                PlanGroupRow(
                    group = group,
                    order = order,
                    requestTime = requestTime,
                    elapsedSinceResponseSeconds = elapsedSinceResponseSeconds
                )
            }
        }
    }
}

@Composable
private fun PlanGroupRow(
    group: PlanGroup,
    order: PlanOrder,
    requestTime: Long?,
    elapsedSinceResponseSeconds: Long
) {
    val locale = LocalConfiguration.current.locales[0]
    val zone = ZoneId.systemDefault()
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column(modifier = Modifier.weight(1f)) {
                if (order.name.isNullOrEmpty()) {
                    Text(text = group.id, style = MaterialTheme.typography.labelSmall)
                }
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
        val started = group.started
        if (started != null && group.state != "waiting") {
            Text(
                text = stringResource(
                    R.string.plan_started,
                    formatTimeText(started, locale, zone)
                ),
                style = MaterialTheme.typography.bodySmall
            )
        }
        if (group.state == "running") {
            PlanGroupProgress(group)
        }
        PlanGroupDuration(
            group = group,
            requestTime = requestTime,
            elapsedSinceResponseSeconds = elapsedSinceResponseSeconds
        )
    }
}

@Composable
private fun PlanGroupProgress(group: PlanGroup) {
    val step = groupStepText(group.step)?.let { stringResource(it) }
    if (step != null) {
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
private fun PlanGroupDuration(
    group: PlanGroup,
    requestTime: Long?,
    elapsedSinceResponseSeconds: Long
) {
    val seconds = groupDurationSeconds(
        group = group,
        requestTime = requestTime,
        elapsedSinceResponseSeconds = elapsedSinceResponseSeconds
    )
    if (seconds != null) {
        val parts = durationParts(seconds, includeDays = false)
        val text = if (parts.hours > 0L) {
            stringResource(
                R.string.plan_duration_hours_minutes,
                parts.hours,
                parts.minutes
            )
        } else {
            stringResource(R.string.plan_duration_minutes, parts.minutes)
        }
        Text(text = text, style = MaterialTheme.typography.bodySmall)
    }
}

@Composable
private fun PlanWaitingRow(waiting: WaitingOrder) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Text(
            text = waitingDisplayName(waiting),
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
