package com.errerererrerer.roost.status

import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import com.errerererrerer.roost.DurationParts
import com.errerererrerer.roost.R
import com.errerererrerer.roost.durationParts
import com.errerererrerer.roost.formatDateText
import java.time.Instant
import java.time.ZoneId
import java.util.Locale

fun visiblePlan(status: ServerStatus): PlanProgress? =
    if (status.approvals) status.planProgress else null

fun runningGroup(progress: PlanProgress): PlanGroup? {
    val order = progress.order ?: return null
    if (order.state != "running") return null
    return order.groups.firstOrNull { it.state == "running" }
}

fun doneGroups(order: PlanOrder): Int = order.groups.count { it.state == "done" }

fun visibleRound(round: Int?): Int? = if (round != null && round > 0) round else null

fun statusBelowName(fontScale: Float): Boolean = fontScale >= 1.3f

internal enum class StateColorRole {
    PRIMARY,
    TERTIARY,
    ERROR,
    ON_SURFACE_VARIANT
}

internal fun botStateColorRole(state: String?): StateColorRole = when (state) {
    "running" -> StateColorRole.TERTIARY
    "unresponsive" -> StateColorRole.ERROR
    else -> StateColorRole.ON_SURFACE_VARIANT
}

internal fun modelStateColorRole(state: String?): StateColorRole = when (state) {
    "active" -> StateColorRole.TERTIARY
    "inactive" -> StateColorRole.ON_SURFACE_VARIANT
    else -> StateColorRole.ERROR
}

internal fun planStateColorRole(state: String?): StateColorRole = when (state) {
    "done" -> StateColorRole.TERTIARY
    "running" -> StateColorRole.PRIMARY
    "rejected", "stopped" -> StateColorRole.ERROR
    else -> StateColorRole.ON_SURFACE_VARIANT
}

@Composable
internal fun stateRoleColor(role: StateColorRole): Color = when (role) {
    StateColorRole.PRIMARY -> MaterialTheme.colorScheme.primary
    StateColorRole.TERTIARY -> MaterialTheme.colorScheme.tertiary
    StateColorRole.ERROR -> MaterialTheme.colorScheme.error
    StateColorRole.ON_SURFACE_VARIANT -> MaterialTheme.colorScheme.onSurfaceVariant
}

data class ExpectedEndPresentation(
    val epochSeconds: Long,
    val includeDate: Boolean
)

fun planEstimateDuration(showEstimates: Boolean, group: PlanGroup): DurationParts? {
    if (!showEstimates || (group.state != "running" && group.state != "waiting")) return null
    val seconds = group.estimatedSeconds ?: return null
    if (!seconds.isFinite() || seconds <= 0.0) return null
    val minutes = Math.round(seconds / 60.0)
    return durationParts(minutes * 60L, includeDays = false)
}

fun planExpectedEnd(
    showEstimates: Boolean,
    order: PlanOrder,
    requestTime: Long?,
    zone: ZoneId
): ExpectedEndPresentation? {
    if (!showEstimates || order.state != "running" || requestTime == null) return null
    val expectedEnd = order.expectedEnd ?: return null
    if (!expectedEnd.isFinite() || expectedEnd <= 0.0) return null
    val roundedEnd = Math.ceil(expectedEnd / 300.0) * 300.0
    val epochSeconds = roundedEnd.toLong()
    val endDate = Instant.ofEpochSecond(epochSeconds).atZone(zone).toLocalDate()
    val requestDate = Instant.ofEpochSecond(requestTime).atZone(zone).toLocalDate()
    return ExpectedEndPresentation(epochSeconds, endDate != requestDate)
}

fun planFraction(order: PlanOrder): Float {
    if (order.groups.isEmpty()) return 0f
    return doneGroups(order).toFloat() / order.groups.size.toFloat()
}

fun elapsedMinutes(group: PlanGroup): Int? = group.elapsedSeconds?.let { (it / 60).toInt() }

fun groupStateText(state: String?): Int? = when (state) {
    "waiting" -> R.string.plan_state_waiting
    "running" -> R.string.plan_state_running
    "done" -> R.string.plan_state_done
    "rejected" -> R.string.plan_state_rejected
    "stopped" -> R.string.plan_state_stopped
    else -> null
}

fun groupStepText(step: String?): Int? = when (step) {
    "planner" -> R.string.plan_step_planner
    "coder" -> R.string.plan_step_coder
    "gates" -> R.string.plan_step_gates
    "review" -> R.string.plan_step_review
    "push" -> R.string.plan_step_push
    else -> null
}

fun orderResultText(state: String?): Int? = when (state) {
    "running" -> R.string.plan_result_running
    "done" -> R.string.plan_result_done
    "rejected" -> R.string.plan_result_rejected
    "stopped" -> R.string.plan_result_stopped
    else -> null
}

fun planDisplayName(order: PlanOrder): String {
    val name = order.name
    return if (name.isNullOrEmpty()) order.plan else name
}

fun waitingDisplayName(order: WaitingOrder): String {
    val name = order.name
    return if (name.isNullOrEmpty()) order.plan else name
}

fun planNowGroupLabel(group: PlanGroup, order: PlanOrder): String =
    if (order.name.isNullOrEmpty()) group.id else group.title

data class PlanDateMarker(
    val groupIndex: Int,
    val date: String
)

fun planDateMarkers(order: PlanOrder, locale: Locale, zone: ZoneId): List<PlanDateMarker> {
    val markers = mutableListOf<PlanDateMarker>()
    var previousDate = order.started?.let { formatDateText(it, locale, zone) }

    for ((index, group) in order.groups.withIndex()) {
        val started = group.started
        if (started == null || group.state == "waiting") continue
        val date = formatDateText(started, locale, zone)
        if (date != previousDate) {
            markers.add(PlanDateMarker(index, date))
        }
        previousDate = date
    }
    return markers
}

fun groupDurationSeconds(
    group: PlanGroup,
    requestTime: Long?,
    elapsedSinceResponseSeconds: Long = 0
): Long? {
    val started = group.started
    val ended = group.ended
    val requestDuration = if (started != null && requestTime != null) requestTime - started else null
    val endDuration = if (started != null && ended != null) ended - started else null
    val base = when (group.state) {
        "waiting" -> return null
        "running" -> group.durationSeconds ?: group.elapsedSeconds ?: requestDuration
        "done", "rejected", "stopped" -> group.durationSeconds ?: endDuration
        else -> null
    } ?: return null
    val total = if (group.state == "running") {
        base + elapsedSinceResponseSeconds.coerceAtLeast(0L)
    } else {
        base
    }
    return total.coerceAtLeast(0L)
}
