package com.errerererrerer.roost.usage

import androidx.lifecycle.viewModelScope
import com.errerererrerer.roost.http.ApiResult
import com.errerererrerer.roost.status.StatusError
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class UsageViewModelTest {
    private val validBody = "{\"tokens\":{\"today\":[],\"week\":[]},\"cpu\":null,\"memory\":null,\"gpu\":null}"
    private val validUsage = Usage(
        tokens = TokenTable(emptyList<BotTokens>(), emptyList<BotTokens>()),
        cpu = null,
        memory = null,
        gpu = null
    )

    private fun TestScope.useUsageTestMain() {
        Dispatchers.setMain(StandardTestDispatcher(testScheduler))
    }

    @After
    fun resetUsageMainDispatcher() {
        Dispatchers.resetMain()
    }

    @Test
    fun watchRefreshesImmediatelyEveryThreeSecondsAndStopsAfterCancellation() = runTest {
        useUsageTestMain()
        var requests = 0
        val viewModel = UsageViewModel {
            requests += 1
            ApiResult.Success(validBody)
        }

        val watcher = launch { viewModel.watch() }
        runCurrent()
        assertEquals(1, requests)

        advanceTimeBy(2_999)
        runCurrent()
        assertEquals(1, requests)
        advanceTimeBy(1)
        runCurrent()
        assertEquals(2, requests)

        watcher.cancel()
        runCurrent()
        advanceTimeBy(20_000)
        runCurrent()
        assertEquals(2, requests)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun resetWaitsForTheCurrentAnswerAndReadsTheNewOne() = runTest {
        useUsageTestMain()
        val calls = mutableListOf<String>()
        val first = CompletableDeferred<Unit>()
        val viewModel = UsageViewModel(
            reset = {
                calls += "reset"
                ApiResult.Success("{}")
            }
        ) {
            calls += "load"
            if (calls.size == 1) first.await()
            ApiResult.Success(validBody)
        }
        viewModel.refresh()
        runCurrent()
        viewModel.resetMaxima()
        runCurrent()
        assertEquals(listOf("load"), calls)

        first.complete(Unit)
        runCurrent()
        assertEquals(listOf("load", "reset", "load"), calls)
        assertEquals(validUsage, viewModel.state.value.usage)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun failedResetShowsTheReasonAndKeepsTheValues() = runTest {
        useUsageTestMain()
        var result: ApiResult = ApiResult.Offline
        var loads = 0
        val viewModel = UsageViewModel(reset = { result }) {
            loads += 1
            ApiResult.Success(validBody)
        }
        viewModel.refresh()
        runCurrent()
        for ((answer, error) in listOf(
            ApiResult.Offline to StatusError.OFFLINE,
            ApiResult.Refused(401, "") to StatusError.UNPAIRED,
            ApiResult.Refused(500, "") to StatusError.SERVER
        )) {
            result = answer
            viewModel.resetMaxima()
            runCurrent()
            assertEquals(error, viewModel.state.value.error)
        }
        assertEquals(1, loads)
        assertEquals(validUsage, viewModel.state.value.usage)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun watchStartsNextRefreshThreeSecondsAfterPreviousStart() = runTest {
        useUsageTestMain()
        val starts = mutableListOf<Long>()
        val viewModel = UsageViewModel {
            starts += testScheduler.currentTime
            delay(1_000)
            ApiResult.Success(validBody)
        }

        val watcher = launch { viewModel.watch() }
        runCurrent()
        assertEquals(listOf(0L), starts)

        advanceTimeBy(2_999)
        runCurrent()
        assertEquals(listOf(0L), starts)
        advanceTimeBy(1)
        runCurrent()
        assertEquals(listOf(0L, 3_000L), starts)

        watcher.cancel()
        runCurrent()
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun watchWaitsForLongRefreshWithoutOverlappingReads() = runTest {
        useUsageTestMain()
        val starts = mutableListOf<Long>()
        var active = 0
        var maxActive = 0
        val viewModel = UsageViewModel {
            starts += testScheduler.currentTime
            active += 1
            maxActive = maxOf(maxActive, active)
            try {
                delay(4_000)
                ApiResult.Success(validBody)
            } finally {
                active -= 1
            }
        }

        val watcher = launch { viewModel.watch() }
        runCurrent()
        assertEquals(listOf(0L), starts)
        assertEquals(1, maxActive)

        advanceTimeBy(3_000)
        runCurrent()
        assertEquals(listOf(0L), starts)
        advanceTimeBy(999)
        runCurrent()
        assertEquals(listOf(0L), starts)
        advanceTimeBy(1)
        runCurrent()
        assertEquals(listOf(0L, 4_000L), starts)
        assertEquals(1, maxActive)

        watcher.cancel()
        runCurrent()
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun cancellingWatchStopsAnInflightRequest() = runTest {
        useUsageTestMain()
        val pending = CompletableDeferred<ApiResult>()
        var requests = 0
        val viewModel = UsageViewModel {
            requests += 1
            pending.await()
        }

        val watcher = launch { viewModel.watch() }
        runCurrent()
        assertEquals(1, requests)
        assertEquals(true, viewModel.state.value.loading)

        watcher.cancel()
        runCurrent()
        assertEquals(false, viewModel.state.value.loading)
        advanceTimeBy(30_000)
        runCurrent()
        assertEquals(1, requests)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun refreshDuringInflightRequestSendsOnlyOneRequest() = runTest {
        useUsageTestMain()
        val pending = CompletableDeferred<ApiResult>()
        var requests = 0
        val viewModel = UsageViewModel {
            requests += 1
            pending.await()
        }

        viewModel.refresh()
        viewModel.refresh()
        runCurrent()
        assertEquals(1, requests)
        assertEquals(true, viewModel.state.value.loading)

        pending.complete(ApiResult.Success(validBody))
        advanceUntilIdle()
        assertEquals(validUsage, viewModel.state.value.usage)
        assertEquals(false, viewModel.state.value.loading)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun errorsRetainLastUsageAndValidResponseClearsError() = runTest {
        useUsageTestMain()
        val cases = listOf(
            ApiResult.Offline to StatusError.OFFLINE,
            ApiResult.Refused(401, "") to StatusError.UNPAIRED,
            ApiResult.Refused(404, "") to StatusError.SERVER,
            ApiResult.Refused(500, "") to StatusError.SERVER,
            ApiResult.Success("not JSON") to StatusError.SERVER
        )

        for ((failure, expectedError) in cases) {
            var result: ApiResult = ApiResult.Success(validBody)
            val viewModel = UsageViewModel { result }
            viewModel.refresh()
            advanceUntilIdle()
            assertEquals(validUsage, viewModel.state.value.usage)

            result = failure
            viewModel.refresh()
            advanceUntilIdle()
            assertEquals(expectedError, viewModel.state.value.error)
            assertEquals(validUsage, viewModel.state.value.usage)
            assertEquals(false, viewModel.state.value.loading)

            result = ApiResult.Success(validBody)
            viewModel.refresh()
            advanceUntilIdle()
            assertEquals(null, viewModel.state.value.error)
            assertEquals(validUsage, viewModel.state.value.usage)
            viewModel.viewModelScope.cancel()
        }
    }
}
