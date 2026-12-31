package com.errerererrerer.roost.status

import com.errerererrerer.roost.R

fun visiblePlan(status: ServerStatus): PlanProgress? =
    if (status.approvals) status.planProgress else null

fun runningGroup(progress: PlanProgress): PlanGroup? {
    val order = progress.order ?: return null
    if (order.state != "running") return null
    return order.groups.firstOrNull { it.state == "running" }
}

fun doneGroups(order: PlanOrder): Int = order.groups.count { it.state == "done" }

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
