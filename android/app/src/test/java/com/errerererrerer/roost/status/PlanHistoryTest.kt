package com.errerererrerer.roost.status

import com.errerererrerer.roost.R
import com.errerererrerer.roost.http.ApiResult
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class PlanHistoryTest {
    private fun TestScope.useHistoryTestMain() {
        Dispatchers.setMain(StandardTestDispatcher(testScheduler))
    }

    @After
    fun resetHistoryMainDispatcher() {
        Dispatchers.resetMain()
    }
    @Test
    fun parsesHistoryPageAndOptionalOrderFields() {
        val body = """{"orders":[{"id":"20261231-040000","plan":"plan-x.md","duration_seconds":125}],"next_before":"20261231-040000","more":true}"""
        val expected = PlanHistoryPage(
            orders = listOf(
                PlanOrder(id = "20261231-040000", plan = "plan-x.md", durationSeconds = 125L)
            ),
            nextBefore = "20261231-040000",
            more = true
        )

        assertEquals(expected, parsePlanHistory(body))

        val sparse = requireNotNull(parsePlanHistory("""{"orders":[{"id":"20261231-030000","plan":"plan-y.md"}]}"""))
        assertEquals(
            PlanHistoryPage(orders = listOf(PlanOrder(id = "20261231-030000", plan = "plan-y.md"))),
            sparse
        )
        assertEquals(null, sparse.orders.single().durationSeconds)
        assertEquals(null, parsePlanHistory("not JSON"))
    }

    @Test
    fun openAndLoadOlderUseCursorAndDeduplicateOrders() = runTest {
        useHistoryTestMain()
        val firstBody = """{"orders":[{"id":"20261231-040000","plan":"plan-x.md"},{"id":"20261231-030000","plan":"plan-x.md"}],"next_before":"20261231-030000","more":true}"""
        val secondBody = """{"orders":[{"id":"20261231-030000","plan":"plan-x.md"},{"id":"20261231-020000","plan":"plan-x.md"}],"next_before":"20261231-020000","more":false}"""
        val requests = mutableListOf<String?>()
        val viewModel = PlanHistoryViewModel { before ->
            requests += before
            if (before == null) ApiResult.Success(firstBody) else ApiResult.Success(secondBody)
        }

        viewModel.open()
        advanceUntilIdle()

        assertEquals(listOf<String?>(null), requests)
        assertEquals(listOf("20261231-040000", "20261231-030000"), viewModel.state.value.orders.map { it.id })
        assertEquals(true, viewModel.state.value.more)

        viewModel.loadOlder()
        advanceUntilIdle()

        assertEquals(listOf<String?>(null, "20261231-030000"), requests)
        assertEquals(
            listOf("20261231-040000", "20261231-030000", "20261231-020000"),
            viewModel.state.value.orders.map { it.id }
        )
        assertEquals(false, viewModel.state.value.more)
    }

    @Test
    fun loadOlderDuringLoadingSendsOnlyOneRequest() = runTest {
        useHistoryTestMain()
        val firstBody = """{"orders":[{"id":"20261231-040000","plan":"plan-x.md"}],"next_before":"20261231-040000","more":true}"""
        val secondBody = """{"orders":[{"id":"20261231-030000","plan":"plan-x.md"}],"next_before":"20261231-030000","more":false}"""
        val pending = CompletableDeferred<ApiResult>()
        val requests = mutableListOf<String?>()
        val viewModel = PlanHistoryViewModel { before ->
            requests += before
            if (before == null) ApiResult.Success(firstBody) else pending.await()
        }

        viewModel.open()
        advanceUntilIdle()
        viewModel.loadOlder()
        viewModel.loadOlder()
        runCurrent()

        assertEquals(listOf<String?>(null, "20261231-040000"), requests)
        assertEquals(true, viewModel.state.value.loading)

        pending.complete(ApiResult.Success(secondBody))
        advanceUntilIdle()
        assertEquals(2, requests.size)
        assertEquals(false, viewModel.state.value.loading)
    }

    @Test
    fun olderFailureKeepsOrdersAndRetryUsesSameCursor() = runTest {
        useHistoryTestMain()
        val firstBody = """{"orders":[{"id":"20261231-040000","plan":"plan-x.md"}],"next_before":"20261231-040000","more":true}"""
        val secondBody = """{"orders":[{"id":"20261231-030000","plan":"plan-x.md"}],"next_before":"20261231-030000","more":false}"""
        val requests = mutableListOf<String?>()
        var olderAttempts = 0
        val viewModel = PlanHistoryViewModel { before ->
            requests += before
            if (before == null) {
                ApiResult.Success(firstBody)
            } else {
                olderAttempts += 1
                if (olderAttempts == 1) ApiResult.Offline else ApiResult.Success(secondBody)
            }
        }

        viewModel.open()
        advanceUntilIdle()
        viewModel.loadOlder()
        advanceUntilIdle()

        assertEquals(listOf("20261231-040000"), viewModel.state.value.orders.map { it.id })
        assertEquals(PlanHistoryError.OFFLINE, viewModel.state.value.error)
        assertEquals(true, viewModel.state.value.more)

        viewModel.retry()
        advanceUntilIdle()

        assertEquals(listOf<String?>(null, "20261231-040000", "20261231-040000"), requests)
        assertEquals(listOf("20261231-040000", "20261231-030000"), viewModel.state.value.orders.map { it.id })
        assertEquals(null, viewModel.state.value.error)
        assertEquals(false, viewModel.state.value.more)
    }

    @Test
    fun notFoundMarksHistoryUnavailable() = runTest {
        useHistoryTestMain()
        var requests = 0
        val viewModel = PlanHistoryViewModel {
            requests += 1
            ApiResult.Refused(404, "")
        }

        viewModel.open()
        advanceUntilIdle()

        assertEquals(1, requests)
        assertEquals(true, viewModel.state.value.unavailable)
        assertEquals(null, viewModel.state.value.error)
        assertEquals(false, viewModel.state.value.loading)

        viewModel.loadOlder()
        advanceUntilIdle()
        assertEquals(1, requests)
    }

    @Test
    fun rejectedBeforeStartUsesHistoryResultWithKnownOrderStart() {
        val beforeStart = PlanOrder(
            id = "20261231-040000",
            plan = "plan-x.md",
            state = "rejected",
            started = 1798689600L,
            groups = listOf(PlanGroup(id = "35a", title = "Title 35a"))
        )
        val rejectedGroup = beforeStart.copy(
            groups = listOf(PlanGroup(id = "35a", title = "Title 35a", state = "rejected"))
        )

        assertEquals(R.string.plan_history_rejected, planHistoryResult(beforeStart))
        assertEquals(R.string.plan_history_rejected, planHistoryResult(beforeStart.copy(started = null)))
        assertEquals(R.string.plan_result_rejected, planHistoryResult(rejectedGroup))
    }
}
