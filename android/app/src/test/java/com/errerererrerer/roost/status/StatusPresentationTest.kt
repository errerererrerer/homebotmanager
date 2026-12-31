package com.errerererrerer.roost.status

import com.errerererrerer.roost.DurationParts
import com.errerererrerer.roost.R
import java.time.Instant
import java.time.ZoneId
import java.util.Locale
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

    private fun order(
        state: String? = "running",
        groups: List<PlanGroup> = emptyList(),
        name: String? = null,
        started: Long? = null,
        expectedEnd: Double? = null
    ) = PlanOrder(
        id = "20261231-040000",
        plan = "plan-x.md",
        state = state,
        groups = groups,
        name = name,
        started = started,
        expectedEnd = expectedEnd
    )

    private fun group(
        id: String,
        state: String? = null,
        step: String? = null,
        round: Int? = null,
        elapsed: Long? = null,
        started: Long? = null,
        ended: Long? = null,
        duration: Long? = null,
        estimate: Double? = null
    ) = PlanGroup(
        id = id,
        title = "Title $id",
        state = state,
        step = step,
        round = round,
        elapsedSeconds = elapsed,
        started = started,
        ended = ended,
        durationSeconds = duration,
        estimatedSeconds = estimate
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

    @Test
    fun displayNamesUseNonEmptyPlanNameAndLegacyFallback() {
        val namedOrder = order(name = "Quarterly report")
        val legacyOrder = order()
        val emptyNameOrder = order(name = "")
        val namedGroup = group("35b")
        val namedWaiting = WaitingOrder(
            id = "20261231-050000",
            plan = "plan-y.md",
            reason = "queue",
            name = "Waiting report"
        )
        val legacyWaiting = namedWaiting.copy(name = null)

        assertEquals("Quarterly report", planDisplayName(namedOrder))
        assertEquals("plan-x.md", planDisplayName(legacyOrder))
        assertEquals("plan-x.md", planDisplayName(emptyNameOrder))
        assertEquals("Waiting report", waitingDisplayName(namedWaiting))
        assertEquals("plan-y.md", waitingDisplayName(legacyWaiting))
        assertEquals("Title 35b", planNowGroupLabel(namedGroup, namedOrder))
        assertEquals("35b", planNowGroupLabel(namedGroup, legacyOrder))
    }

    @Test
    fun dateMarkersOnlyAppearAtLocalDateChanges() {
        val currentOrder = order(
            groups = listOf(
                group("first", state = "done", started = Instant.parse("2023-12-31T21:00:00Z").epochSecond),
                group("waiting", state = "waiting", started = Instant.parse("2024-01-01T00:00:00Z").epochSecond),
                group("second", state = "running", started = Instant.parse("2024-01-01T01:00:00Z").epochSecond),
                group("third", state = "done", started = Instant.parse("2024-01-01T02:00:00Z").epochSecond),
                group("fourth", state = "stopped", started = Instant.parse("2024-01-02T03:00:00Z").epochSecond),
                group("missing", state = "running")
            ),
            started = Instant.parse("2023-12-31T20:00:00Z").epochSecond
        )

        assertEquals(
            listOf(
                PlanDateMarker(2, "Jan 1, 2024"),
                PlanDateMarker(4, "Jan 2, 2024")
            ),
            planDateMarkers(currentOrder, Locale.US, ZoneId.of("UTC"))
        )
        assertEquals(
            emptyList<PlanDateMarker>(),
            planDateMarkers(order(groups = listOf(group("old"))), Locale.US, ZoneId.of("UTC"))
        )
    }

    @Test
    fun dateMarkersUseOrderDateAndRequestedZone() {
        val currentOrder = order(
            groups = listOf(group("first", state = "done", started = 1704065400L)),
            started = Instant.parse("2023-12-30T20:00:00Z").epochSecond
        )

        assertEquals(
            listOf(PlanDateMarker(0, "Dec 31, 2023")),
            planDateMarkers(currentOrder, Locale.US, ZoneId.of("UTC"))
        )
        assertEquals(
            listOf(PlanDateMarker(0, "Jan 1, 2024")),
            planDateMarkers(currentOrder, Locale.US, ZoneId.of("Europe/Warsaw"))
        )
    }

    @Test
    fun runningDurationUsesNewAndLegacySourcesAndResponseIncrement() {
        val withDuration = group("run", state = "running", started = 100, duration = 120)
        val withElapsed = withDuration.copy(durationSeconds = null, elapsedSeconds = 120)
        val withRequestTime = withDuration.copy(durationSeconds = null, elapsedSeconds = null)

        assertEquals(125L, groupDurationSeconds(withDuration, requestTime = 1000, elapsedSinceResponseSeconds = 5))
        assertEquals(125L, groupDurationSeconds(withElapsed, requestTime = 1000, elapsedSinceResponseSeconds = 5))
        assertEquals(35L, groupDurationSeconds(withRequestTime, requestTime = 130, elapsedSinceResponseSeconds = 5))
        assertEquals(120L, groupDurationSeconds(withDuration, requestTime = null, elapsedSinceResponseSeconds = -5))
        assertEquals(0L, groupDurationSeconds(withDuration.copy(durationSeconds = -10), requestTime = null))
    }

    @Test
    fun finishedDurationsAreFixedAndUseDurationOrEndTimes() {
        for (state in listOf("done", "rejected", "stopped")) {
            val fromEnd = group("finished", state = state, started = 100, ended = 700)
            val fromDuration = fromEnd.copy(durationSeconds = 450, ended = null)

            assertEquals(600L, groupDurationSeconds(fromEnd, requestTime = 1000, elapsedSinceResponseSeconds = 50))
            assertEquals(450L, groupDurationSeconds(fromDuration, requestTime = 1000, elapsedSinceResponseSeconds = 50))
        }
    }

    @Test
    fun stoppedAndWaitingGroupsDoNotInventGrowingDurations() {
        val stoppedWithoutEnd = group("stopped", state = "stopped", started = 100)
        val stoppedWithDuration = stoppedWithoutEnd.copy(durationSeconds = 250)
        val waiting = group("waiting", state = "waiting", started = 100, duration = 250)

        assertEquals(null, groupDurationSeconds(stoppedWithoutEnd, requestTime = 1000, elapsedSinceResponseSeconds = 50))
        assertEquals(250L, groupDurationSeconds(stoppedWithDuration, requestTime = 1000, elapsedSinceResponseSeconds = 50))
        assertEquals(null, groupDurationSeconds(waiting, requestTime = 1000, elapsedSinceResponseSeconds = 50))
        assertEquals(null, groupDurationSeconds(group("old", state = "running"), requestTime = 1000))
    }

    @Test
    fun visibleRoundOnlyShowsPositiveRounds() {
        assertEquals(null, visibleRound(null))
        assertEquals(null, visibleRound(0))
        assertEquals(null, visibleRound(-1))
        assertEquals(1, visibleRound(1))
        assertEquals(2, visibleRound(2))
    }

    @Test
    fun statusBelowNameStartsAtLargeFontScale() {
        assertEquals(false, statusBelowName(1.29f))
        assertEquals(true, statusBelowName(1.3f))
        assertEquals(true, statusBelowName(2.0f))
    }

    @Test
    fun botStateColorRoleMapsKnownStatesAndFallbacks() {
        assertEquals(StateColorRole.TERTIARY, botStateColorRole("running"))
        assertEquals(StateColorRole.ERROR, botStateColorRole("unresponsive"))
        assertEquals(StateColorRole.ON_SURFACE_VARIANT, botStateColorRole("stopped"))
        assertEquals(StateColorRole.ON_SURFACE_VARIANT, botStateColorRole("future-state"))
        assertEquals(StateColorRole.ON_SURFACE_VARIANT, botStateColorRole(null))
    }

    @Test
    fun modelStateColorRoleMapsKnownStatesAndFallbacks() {
        assertEquals(StateColorRole.TERTIARY, modelStateColorRole("active"))
        assertEquals(StateColorRole.ON_SURFACE_VARIANT, modelStateColorRole("inactive"))
        assertEquals(StateColorRole.ERROR, modelStateColorRole("unknown"))
        assertEquals(StateColorRole.ERROR, modelStateColorRole("future-state"))
        assertEquals(StateColorRole.ERROR, modelStateColorRole(null))
    }

    @Test
    fun planStateColorRoleMapsKnownStatesAndFallbacks() {
        assertEquals(StateColorRole.TERTIARY, planStateColorRole("done"))
        assertEquals(StateColorRole.PRIMARY, planStateColorRole("running"))
        assertEquals(StateColorRole.ERROR, planStateColorRole("rejected"))
        assertEquals(StateColorRole.ERROR, planStateColorRole("stopped"))
        assertEquals(StateColorRole.ON_SURFACE_VARIANT, planStateColorRole("waiting"))
        assertEquals(StateColorRole.ON_SURFACE_VARIANT, planStateColorRole("future-state"))
        assertEquals(StateColorRole.ON_SURFACE_VARIANT, planStateColorRole(null))
    }

    @Test
    fun estimateDurationIsVisibleOnlyForPositiveRunningAndWaitingGroups() {
        val running = group("run", state = "running", estimate = 840.5)
        val waiting = group("wait", state = "waiting", estimate = 5400.0)

        assertEquals(DurationParts(0, 0, 14), planEstimateDuration(true, running))
        assertEquals(DurationParts(0, 1, 30), planEstimateDuration(true, waiting))
        assertEquals(
            DurationParts(0, 0, 2),
            planEstimateDuration(true, group("round", state = "running", estimate = 90.0))
        )
        for (state in listOf("done", "rejected", "stopped")) {
            assertEquals(
                null,
                planEstimateDuration(true, group("finished", state = state, estimate = 840.5))
            )
        }
        assertEquals(null, planEstimateDuration(false, running))
        assertEquals(null, planEstimateDuration(true, running.copy(estimatedSeconds = null)))
        assertEquals(null, planEstimateDuration(true, running.copy(estimatedSeconds = 0.0)))
        assertEquals(null, planEstimateDuration(true, running.copy(estimatedSeconds = -1.0)))
        assertEquals(null, planEstimateDuration(true, running.copy(state = null)))
    }

    @Test
    fun expectedEndRoundsUpToFiveMinutesAndKeepsExactMultiples() {
        val requestTime = Instant.parse("2026-01-01T12:00:00Z").epochSecond
        val twelveOne = Instant.parse("2026-01-01T12:01:00Z").epochSecond.toDouble()
        val twelveFive = Instant.parse("2026-01-01T12:05:00Z").epochSecond
        val running = order(state = "running")

        assertEquals(
            ExpectedEndPresentation(twelveFive, includeDate = false),
            planExpectedEnd(
                true,
                running.copy(expectedEnd = twelveOne + 0.5),
                requestTime,
                ZoneId.of("UTC")
            )
        )
        assertEquals(
            ExpectedEndPresentation(twelveFive, includeDate = false),
            planExpectedEnd(
                true,
                running.copy(expectedEnd = twelveFive.toDouble()),
                requestTime,
                ZoneId.of("UTC")
            )
        )
    }

    @Test
    fun expectedEndDateDecisionUsesThePhoneZone() {
        val requestTime = Instant.parse("2026-01-01T23:58:00Z").epochSecond
        val expectedEnd = Instant.parse("2026-01-02T00:01:00Z").epochSecond.toDouble()
        val roundedEnd = Instant.parse("2026-01-02T00:05:00Z").epochSecond
        val running = order(state = "running", expectedEnd = expectedEnd)

        assertEquals(
            ExpectedEndPresentation(roundedEnd, includeDate = true),
            planExpectedEnd(true, running, requestTime, ZoneId.of("UTC"))
        )
        assertEquals(
            ExpectedEndPresentation(roundedEnd, includeDate = false),
            planExpectedEnd(true, running, requestTime, ZoneId.of("Europe/Warsaw"))
        )
    }

    @Test
    fun expectedEndIsHiddenForHistoryFinishedOrderAndMissingValues() {
        val requestTime = Instant.parse("2026-01-01T12:00:00Z").epochSecond
        val expectedEnd = Instant.parse("2026-01-01T12:05:00Z").epochSecond.toDouble()
        val running = order(state = "running", expectedEnd = expectedEnd)

        assertEquals(null, planExpectedEnd(false, running, requestTime, ZoneId.of("UTC")))
        assertEquals(
            null,
            planExpectedEnd(true, running.copy(state = "done"), requestTime, ZoneId.of("UTC"))
        )
        assertEquals(null, planExpectedEnd(true, running, null, ZoneId.of("UTC")))
        assertEquals(null, planExpectedEnd(true, running.copy(expectedEnd = null), requestTime, ZoneId.of("UTC")))
        assertEquals(null, planExpectedEnd(true, running.copy(expectedEnd = 0.0), requestTime, ZoneId.of("UTC")))
        assertEquals(null, planExpectedEnd(true, running.copy(expectedEnd = -1.0), requestTime, ZoneId.of("UTC")))
    }
}
