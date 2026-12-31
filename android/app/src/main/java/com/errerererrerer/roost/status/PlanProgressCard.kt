package com.errerererrerer.roost.status

import android.os.SystemClock
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.HorizontalDivider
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.unit.dp
import com.errerererrerer.roost.R
import com.errerererrerer.roost.durationParts
import com.errerererrerer.roost.formatDateText
import com.errerererrerer.roost.formatTimeText
import com.errerererrerer.roost.usage.UsageProgress
import com.errerererrerer.roost.theme.RoostCard
import com.errerererrerer.roost.theme.StateLabel
import java.time.ZoneId
import kotlinx.coroutines.delay

@Composable
fun PlanProgressCard(
    progress: PlanProgress,
    requestTime: Long? = null,
    history: Boolean = false,
    modifier: Modifier = Modifier,
    showEstimates: Boolean = false
) {
    val responseElapsedRealtime = remember(progress, requestTime, history) {
        if (history) 0L else SystemClock.elapsedRealtime()
    }
    var elapsedSinceResponseSeconds by remember(responseElapsedRealtime, history) {
        mutableLongStateOf(0L)
    }
    LaunchedEffect(responseElapsedRealtime, history) {
        if (!history) {
            while (true) {
                delay(1000L)
                elapsedSinceResponseSeconds =
                    ((SystemClock.elapsedRealtime() - responseElapsedRealtime) / 1000L)
                        .coerceAtLeast(0L)
            }
        }
    }
    RoostCard(modifier = modifier) {
        Column(
            modifier = Modifier.fillMaxWidth(),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            if (!history) {
                Text(text = planNowText(progress), style = MaterialTheme.typography.titleLarge)
            }
            val order = progress.order
            if (order != null) {
                PlanOrderCard(order, requestTime, elapsedSinceResponseSeconds, showEstimates && !history)
            }
            if (!history) {
                progress.waiting.forEach { waiting ->
                    HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                    PlanWaitingRow(waiting)
                }
            }
        }
    }
}

@Composable
internal fun PlanNameStatusRow(
    name: String,
    status: String?,
    statusColor: Color? = null,
    nameStyle: TextStyle = MaterialTheme.typography.bodyMedium,
    statusIsState: Boolean = true,
    modifier: Modifier = Modifier
) {
    val fontScale = LocalConfiguration.current.fontScale
    val statusContent: @Composable () -> Unit = {
        if (status != null) {
            if (statusIsState) {
                StateLabel(
                    text = status,
                    color = statusColor ?: MaterialTheme.colorScheme.onSurfaceVariant
                )
            } else {
                Text(
                    text = status,
                    color = statusColor ?: Color.Unspecified,
                    style = MaterialTheme.typography.bodySmall
                )
            }
        }
    }
    if (statusBelowName(fontScale)) {
        Column(
            modifier = modifier.fillMaxWidth(),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Text(text = name, style = nameStyle)
            statusContent()
        }
    } else {
        Row(
            modifier = modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Text(text = name, modifier = Modifier.weight(1f), style = nameStyle)
            statusContent()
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
            val round = visibleRound(group.round)
            val label = planNowGroupLabel(group, order)
            return if (round != null) {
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
    elapsedSinceResponseSeconds: Long,
    showEstimates: Boolean
) {
    val locale = LocalConfiguration.current.locales[0]
    val zone = ZoneId.systemDefault()
    Column(
        modifier = Modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        val headerStatus = if (!order.name.isNullOrEmpty()) {
            order.started?.let { started -> formatDateText(started, locale, zone) }
        } else {
            null
        }
        PlanNameStatusRow(
            name = planDisplayName(order),
            status = headerStatus,
            nameStyle = MaterialTheme.typography.titleMedium,
            statusIsState = false
        )
        PlanExpectedEndRow(order, requestTime, showEstimates, zone)
        planHistoryResult(order)?.let { result ->
            Text(
                text = stringResource(result),
                color = stateRoleColor(planStateColorRole(order.state)),
                style = MaterialTheme.typography.bodySmall
            )
        }
        val hasGroupStates = order.groups.any { it.state != null }
        if (hasGroupStates) {
            UsageProgress(percent = planFraction(order) * 100.0, thickness = 6.dp)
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
                elapsedSinceResponseSeconds = elapsedSinceResponseSeconds,
                showEstimates = showEstimates
            )
        }
    }
}

@Composable
private fun PlanExpectedEndRow(
    order: PlanOrder,
    requestTime: Long?,
    showEstimates: Boolean,
    zone: ZoneId
) {
    val end = planExpectedEnd(showEstimates, order, requestTime, zone) ?: return
    val locale = LocalConfiguration.current.locales[0]
    val time = formatTimeText(end.epochSeconds, locale, zone)
    val text = if (end.includeDate) {
        stringResource(
            R.string.plan_expected_end_date,
            time,
            formatDateText(end.epochSeconds, locale, zone)
        )
    } else {
        stringResource(R.string.plan_expected_end, time)
    }
    Text(
        text = text,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        style = MaterialTheme.typography.bodySmall
    )
}

@Composable
private fun PlanGroupRow(
    group: PlanGroup,
    order: PlanOrder,
    requestTime: Long?,
    elapsedSinceResponseSeconds: Long,
    showEstimates: Boolean
) {
    val locale = LocalConfiguration.current.locales[0]
    val zone = ZoneId.systemDefault()
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        if (order.name.isNullOrEmpty()) {
            Text(text = group.id, style = MaterialTheme.typography.labelSmall)
        }
        val stateResource = groupStateText(group.state)
        PlanNameStatusRow(
            name = group.title,
            status = stateResource?.let { stringResource(it) },
            statusColor = stateRoleColor(planStateColorRole(group.state)),
            nameStyle = MaterialTheme.typography.bodyMedium
        )
        val started = group.started
        if (started != null && group.state != "waiting") {
            Text(
                text = stringResource(
                    R.string.plan_started,
                    formatTimeText(started, locale, zone)
                ),
                color = MaterialTheme.colorScheme.onSurfaceVariant,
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
        PlanGroupEstimate(group, showEstimates)
    }
}

@Composable
private fun PlanGroupProgress(group: PlanGroup) {
    val step = groupStepText(group.step)?.let { stringResource(it) }
    if (step != null) {
        Text(
            text = step,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.bodySmall
        )
    }
    val round = visibleRound(group.round)
    if (round != null) {
        Text(
            text = stringResource(R.string.plan_round, round),
            color = MaterialTheme.colorScheme.onSurfaceVariant,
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
        Text(
            text = planDurationText(seconds),
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.bodySmall
        )
    }
}

@Composable
private fun PlanGroupEstimate(group: PlanGroup, showEstimates: Boolean) {
    val parts = planEstimateDuration(showEstimates, group) ?: return
    val text = if (parts.hours > 0L) {
        stringResource(
            R.string.plan_estimate_hours_minutes,
            parts.hours,
            parts.minutes
        )
    } else {
        stringResource(R.string.plan_estimate_minutes, parts.minutes)
    }
    Text(
        text = text,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        style = MaterialTheme.typography.bodySmall
    )
}

@Composable
internal fun planDurationText(seconds: Long): String {
    val parts = durationParts(seconds, includeDays = false)
    return if (parts.hours > 0L) {
        stringResource(
            R.string.plan_duration_hours_minutes,
            parts.hours,
            parts.minutes
        )
    } else {
        stringResource(R.string.plan_duration_minutes, parts.minutes)
    }
}

@Composable
private fun PlanWaitingRow(waiting: WaitingOrder) {
    val reason = if (waiting.reason == "approval") {
        R.string.plan_waiting_approval
    } else {
        R.string.plan_waiting_queue
    }
    PlanNameStatusRow(
        name = waitingDisplayName(waiting),
        status = stringResource(reason),
        statusColor = MaterialTheme.colorScheme.onSurfaceVariant
    )
}
