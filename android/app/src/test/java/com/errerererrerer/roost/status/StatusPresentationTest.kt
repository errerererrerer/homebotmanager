package com.errerererrerer.roost.status

import com.errerererrerer.roost.R
import org.junit.Assert.assertEquals
import org.junit.Test

class StatusPresentationTest {
    private fun status(approvals: Boolean = true, progress: PlanProgress? = null) = ServerStatus(
        mode = "mistral",
        bots = emptyList(),
        queueHeld = false,
        groupRunning = null,
        approvals = approvals,
        planProgress = progress
    )

    private fun order(state: String? = "running", groups: List<PlanGroup> = emptyList()) = PlanOrder(
        id = "20261231-040000",
        plan = "plan-x.md",
        state = state,
        groups = groups
    )

    private fun group(
        id: String,
        state: String? = null,
        step: String? = null,
        round: Int? = null,
        elapsed: Long? = null
    ) = PlanGroup(
        id = id,
        title = "Title $id",
        state = state,
        step = step,
        round = round,
        elapsedSeconds = elapsed
    )

    @Test
    fun visiblePlanIsHiddenWhenApprovalsAreDisabled() {
        val progress = PlanProgress()

        assertEquals(null, visiblePlan(status(approvals = false, progress = progress)))
    }

    @Test
    fun visiblePlanIsNullForOlderServerAndPreservedForNewServer() {
        val progress = PlanProgress()

        assertEquals(null, visiblePlan(status()))
        assertEquals(progress, visiblePlan(status(progress = progress)))
    }

    @Test
    fun runningGroupRequiresRunningOrderAndRunningGroup() {
        val running = group("35b", state = "running")
        val runningProgress = PlanProgress(order = order(groups = listOf(running)))

        assertEquals(running, runningGroup(runningProgress))
        assertEquals(
            null,
            runningGroup(PlanProgress(order = order(state = "stopped", groups = listOf(running))))
        )
        assertEquals(
            null,
            runningGroup(PlanProgress(order = order(groups = listOf(group("35a", state = "done")))))
        )
    }

    @Test
    fun doneGroupsAndFractionCountOnlyDoneGroups() {
        val groups = listOf(
            group("1", state = "done"),
            group("2", state = "done"),
            group("3", state = "rejected"),
            group("4", state = "stopped"),
            group("5", state = "running"),
            group("6", state = "waiting"),
            group("7")
        )
        val currentOrder = order(groups = groups)

        assertEquals(2, doneGroups(currentOrder))
        assertEquals(2f / 7f, planFraction(currentOrder), 0f)
    }

    @Test
    fun emptyOrderHasZeroProgress() {
        val emptyOrder = order(groups = emptyList())

        assertEquals(0, doneGroups(emptyOrder))
        assertEquals(0f, planFraction(emptyOrder), 0f)
    }

    @Test
    fun elapsedMinutesUsesWholeMinutesAndNull() {
        assertEquals(0, elapsedMinutes(group("59", elapsed = 59)))
        assertEquals(1, elapsedMinutes(group("60", elapsed = 60)))
        assertEquals(12, elapsedMinutes(group("720", elapsed = 720)))
        assertEquals(null, elapsedMinutes(group("none")))
    }

    @Test
    fun groupStateTextMapsEveryKnownState() {
        assertEquals(R.string.plan_state_waiting, groupStateText("waiting"))
        assertEquals(R.string.plan_state_running, groupStateText("running"))
        assertEquals(R.string.plan_state_done, groupStateText("done"))
        assertEquals(R.string.plan_state_rejected, groupStateText("rejected"))
        assertEquals(R.string.plan_state_stopped, groupStateText("stopped"))
        assertEquals(null, groupStateText("unknown"))
        assertEquals(null, groupStateText(null))
    }

    @Test
    fun groupStepTextMapsEveryKnownStep() {
        assertEquals(R.string.plan_step_planner, groupStepText("planner"))
        assertEquals(R.string.plan_step_coder, groupStepText("coder"))
        assertEquals(R.string.plan_step_gates, groupStepText("gates"))
        assertEquals(R.string.plan_step_review, groupStepText("review"))
        assertEquals(R.string.plan_step_push, groupStepText("push"))
        assertEquals(null, groupStepText("unknown"))
        assertEquals(null, groupStepText(null))
    }

    @Test
    fun orderResultTextMapsEveryKnownResult() {
        assertEquals(R.string.plan_result_running, orderResultText("running"))
        assertEquals(R.string.plan_result_done, orderResultText("done"))
        assertEquals(R.string.plan_result_rejected, orderResultText("rejected"))
        assertEquals(R.string.plan_result_stopped, orderResultText("stopped"))
        assertEquals(null, orderResultText("unknown"))
        assertEquals(null, orderResultText(null))
    }
}
