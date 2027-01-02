package com.errerererrerer.roost.status

import com.errerererrerer.roost.http.ApiResult
import com.errerererrerer.roost.home.HomeTab
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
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

private class StatusBotListStore(
    var saved: List<BotEntry> = emptyList()
) : BotListStore {
    val saves = mutableListOf<List<BotEntry>>()
    var loadPending: CompletableDeferred<List<BotEntry>>? = null
    var loadFailure: Throwable? = null
    var saveFailure: Throwable? = null

    override suspend fun load(): List<BotEntry> {
        loadFailure?.let { throw it }
        return loadPending?.await() ?: saved
    }

    override suspend fun save(bots: List<BotEntry>) {
        saves += bots
        saveFailure?.let { throw it }
        saved = bots
    }

    override suspend fun clear() {
        saved = emptyList()
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class StatusViewModelTest {
    private val validBody = "{\"mode\":\"mistral\",\"bots\":[],\"queue_held\":false,\"group_running\":false}"
    private val validStatus = ServerStatus("mistral", emptyList(), false, false)
    private val serverBody = "{\"mode\":\"custom\",\"services\":{\"custom.service\":\"active\"},\"models\":[{\"id\":\"custom\",\"label\":\"Custom\"}],\"bots\":[{\"name\":\"bot-one\",\"state\":\"running\",\"tasks\":1,\"label\":\"One\"}],\"queue_held\":false,\"group_running\":false,\"approvals\":true}"
    private val serverEntry = BotEntry("bot-one", "One")
    private val progressBody = "{\"mode\":\"mistral\",\"bots\":[],\"queue_held\":false,\"group_running\":null,\"plan_progress\":{\"order\":null,\"waiting\":[{\"id\":\"20261231-050000\",\"plan\":\"plan-y.md\",\"reason\":\"queue\"}]}}"
    private val expectedProgress = PlanProgress(
        waiting = listOf(WaitingOrder("20261231-050000", "plan-y.md", "queue"))
    )

    private fun TestScope.useStatusTestMain() {
        Dispatchers.setMain(StandardTestDispatcher(testScheduler))
    }

    @After
    fun resetStatusMainDispatcher() {
        Dispatchers.resetMain()
    }

    @Test
    fun watchRefreshesImmediatelyEvery15SecondsAndStopsAfterCancellation() = runTest {
        useStatusTestMain()
        var requests = 0
        val viewModel = StatusViewModel {
            requests += 1
            ApiResult.Success(validBody)
        }

        val watcher = launch { viewModel.watch() }
        runCurrent()
        assertEquals(1, requests)

        advanceTimeBy(15_000)
        runCurrent()
        assertEquals(2, requests)

        watcher.cancel()
        runCurrent()
        advanceTimeBy(60_000)
        runCurrent()
        assertEquals(2, requests)
    }

    @Test
    fun watchUsesRequestedIntervalUntilCancelled() = runTest {
        useStatusTestMain()
        val requestTimes = mutableListOf<Long>()
        val viewModel = StatusViewModel {
            requestTimes += testScheduler.currentTime
            ApiResult.Success(validBody)
        }

        val watcher = launch { viewModel.watch(5_000) }
        runCurrent()
        assertEquals(listOf(0L), requestTimes)

        advanceTimeBy(4_999)
        runCurrent()
        assertEquals(listOf(0L), requestTimes)

        advanceTimeBy(1)
        runCurrent()
        assertEquals(listOf(0L, 5_000L), requestTimes)

        watcher.cancel()
        runCurrent()
        advanceTimeBy(60_000)
        runCurrent()
        assertEquals(listOf(0L, 5_000L), requestTimes)
    }

    @Test
    fun statusIntervalUsesFiveSecondsOnlyForStatusTab() {
        assertEquals(5_000L, statusInterval(HomeTab.STATUS))
        assertEquals(15_000L, statusInterval(HomeTab.CHAT))
        assertEquals(15_000L, statusInterval(HomeTab.APPROVALS))
        assertEquals(15_000L, statusInterval(HomeTab.USAGE))
    }

    @Test
    fun offlineAfterSuccessRetainsPlanProgress() = runTest {
        useStatusTestMain()
        var result: ApiResult = ApiResult.Success(progressBody)
        val viewModel = StatusViewModel { result }
        viewModel.refresh()
        advanceUntilIdle()
        val before = requireNotNull(viewModel.state.value.status)
        assertEquals(expectedProgress, before.planProgress)

        result = ApiResult.Offline
        viewModel.refresh()
        advanceUntilIdle()
        val after = requireNotNull(viewModel.state.value.status)
        assertEquals(expectedProgress, after.planProgress)
        assertEquals(before, after)
        assertEquals(StatusError.OFFLINE, viewModel.state.value.error)
    }

    @Test
    fun cancellingWatchStopsAnInflightRequest() = runTest {
        useStatusTestMain()
        val pending = CompletableDeferred<ApiResult>()
        var requests = 0
        val viewModel = StatusViewModel {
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
    }

    @Test
    fun refreshDuringInflightRequestSendsOnlyOneRequest() = runTest {
        useStatusTestMain()
        val pending = CompletableDeferred<ApiResult>()
        var requests = 0
        val viewModel = StatusViewModel {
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
        assertEquals(validStatus, viewModel.state.value.status)
        assertEquals(false, viewModel.state.value.loading)
    }

    @Test
    fun refreshSetsLoadingImmediatelyAndRejectsOverlappingRequests() = runTest {
        useStatusTestMain()
        val firstResponse = CompletableDeferred<ApiResult>()
        val secondResponse = CompletableDeferred<ApiResult>()
        val responses = mutableListOf(firstResponse)
        var requests = 0
        val viewModel = StatusViewModel {
            requests += 1
            responses.removeAt(0).await()
        }

        viewModel.refresh()

        assertEquals(1, requests)
        assertEquals(true, viewModel.state.value.loading)

        firstResponse.complete(ApiResult.Success(validBody))
        advanceUntilIdle()
        assertEquals(validStatus, viewModel.state.value.status)
        assertEquals(emptyList<ModelInfo>(), viewModel.state.value.status?.models)
        assertEquals(false, viewModel.state.value.loading)

        responses += secondResponse
        viewModel.refresh()
        assertEquals(2, requests)
        assertEquals(true, viewModel.state.value.loading)

        viewModel.refresh()
        assertEquals(2, requests)
        assertEquals(true, viewModel.state.value.loading)

        secondResponse.complete(ApiResult.Success(serverBody))
        advanceUntilIdle()
        assertEquals(
            listOf(ModelInfo("custom", "Custom")),
            viewModel.state.value.status?.models
        )
        assertEquals(false, viewModel.state.value.loading)
    }

    @Test
    fun watchAndRefreshShareTheSameMutex() = runTest {
        useStatusTestMain()
        val pending = CompletableDeferred<ApiResult>()
        var requests = 0
        val viewModel = StatusViewModel {
            requests += 1
            pending.await()
        }

        val watcher = launch { viewModel.watch() }
        runCurrent()
        assertEquals(1, requests)
        assertEquals(true, viewModel.state.value.loading)

        viewModel.refresh()
        assertEquals(1, requests)
        assertEquals(true, viewModel.state.value.loading)

        pending.complete(ApiResult.Success(validBody))
        runCurrent()
        assertEquals(validStatus, viewModel.state.value.status)
        assertEquals(false, viewModel.state.value.loading)

        watcher.cancel()
        runCurrent()
    }

    @Test
    fun errorsRetainLastStatusAndValidResponseClearsError() = runTest {
        useStatusTestMain()
        val cases = listOf(
            ApiResult.Offline to StatusError.OFFLINE,
            ApiResult.Refused(401, "") to StatusError.UNPAIRED,
            ApiResult.Refused(500, "") to StatusError.SERVER,
            ApiResult.Success("not JSON") to StatusError.SERVER
        )

        cases.forEach { (failure, expectedError) ->
            var result: ApiResult = ApiResult.Success(validBody)
            val viewModel = StatusViewModel { result }
            viewModel.refresh()
            advanceUntilIdle()
            assertEquals(validStatus, viewModel.state.value.status)

            result = failure
            viewModel.refresh()
            advanceUntilIdle()
            assertEquals(expectedError, viewModel.state.value.error)
            assertEquals(validStatus, viewModel.state.value.status)
            assertEquals(false, viewModel.state.value.loading)

            result = ApiResult.Success(validBody)
            viewModel.refresh()
            advanceUntilIdle()
            assertEquals(null, viewModel.state.value.error)
            assertEquals(validStatus, viewModel.state.value.status)
        }
    }

    @Test
    fun savedBotsAreLoadedBeforeFirstServerResponse() = runTest {
        useStatusTestMain()
        val saved = listOf(BotEntry("saved-bot", "Saved"))
        val store = StatusBotListStore(saved)
        val viewModel = StatusViewModel(store) { ApiResult.Offline }

        runCurrent()

        assertEquals(saved, viewModel.bots.value)
        assertEquals(emptyList<List<BotEntry>>(), store.saves)
    }

    @Test
    fun serverBotsReplaceSavedListAndAreSavedOnlyOnce() = runTest {
        useStatusTestMain()
        val store = StatusBotListStore(listOf(BotEntry("old-bot", "Old")))
        val viewModel = StatusViewModel(store) { ApiResult.Success(serverBody) }
        runCurrent()

        viewModel.refresh()
        advanceUntilIdle()
        assertEquals(listOf(serverEntry), viewModel.bots.value)
        assertEquals(listOf(listOf(serverEntry)), store.saves)

        viewModel.refresh()
        advanceUntilIdle()
        assertEquals(listOf(listOf(serverEntry)), store.saves)
    }

    @Test
    fun offlineResponseKeepsSavedBots() = runTest {
        useStatusTestMain()
        val saved = listOf(BotEntry("saved-bot", "Saved"))
        val store = StatusBotListStore(saved)
        val viewModel = StatusViewModel(store) { ApiResult.Offline }
        runCurrent()

        viewModel.refresh()
        advanceUntilIdle()

        assertEquals(saved, viewModel.bots.value)
        assertEquals(StatusError.OFFLINE, viewModel.state.value.error)
        assertEquals(emptyList<List<BotEntry>>(), store.saves)
    }

    @Test
    fun botsThatTheOwnerRemovedLeaveTheListAndInvalidNamesDoNot() = runTest {
        useStatusTestMain()
        val store = StatusBotListStore(listOf(BotEntry("saved-bot", "Saved")))
        var result: ApiResult = ApiResult.Success(serverBody)
        val viewModel = StatusViewModel(store) { result }
        runCurrent()
        viewModel.refresh()
        advanceUntilIdle()
        assertEquals(listOf(serverEntry), viewModel.bots.value)

        result = ApiResult.Success(
            validBody.replace("\"bots\":[]", "\"bots\":[{\"name\":\"Not valid\",\"state\":\"running\",\"tasks\":0}]")
        )
        viewModel.refresh()
        advanceUntilIdle()
        assertEquals(listOf(serverEntry), viewModel.bots.value)

        result = ApiResult.Success(validBody)
        viewModel.refresh()
        advanceUntilIdle()
        assertEquals(emptyList<BotEntry>(), viewModel.bots.value)
        assertEquals(listOf(listOf(serverEntry), emptyList()), store.saves)
    }

    @Test
    fun storeReadFailureDoesNotStopRefresh() = runTest {
        useStatusTestMain()
        val store = StatusBotListStore()
        store.loadFailure = IllegalStateException("read failed")
        val viewModel = StatusViewModel(store) { ApiResult.Success(serverBody) }

        runCurrent()
        assertEquals(emptyList<BotEntry>(), viewModel.bots.value)

        viewModel.refresh()
        advanceUntilIdle()
        assertEquals(listOf(serverEntry), viewModel.bots.value)
        assertEquals(null, viewModel.state.value.error)
    }

    @Test
    fun storeSaveFailureDoesNotChangeStatusStateOrStopRefresh() = runTest {
        useStatusTestMain()
        val store = StatusBotListStore(listOf(BotEntry("old-bot", "Old")))
        store.saveFailure = IllegalStateException("save failed")
        var result: ApiResult = ApiResult.Success(serverBody)
        val viewModel = StatusViewModel(store) { result }
        runCurrent()

        viewModel.refresh()
        advanceUntilIdle()
        assertEquals(listOf(serverEntry), viewModel.bots.value)
        assertEquals(null, viewModel.state.value.error)
        assertEquals(false, viewModel.state.value.loading)

        result = ApiResult.Offline
        viewModel.refresh()
        advanceUntilIdle()
        assertEquals(StatusError.OFFLINE, viewModel.state.value.error)
        assertEquals(listOf(serverEntry), viewModel.bots.value)
    }

    @Test
    fun lateSavedLoadCannotReplaceServerBots() = runTest {
        useStatusTestMain()
        val pending = CompletableDeferred<List<BotEntry>>()
        val store = StatusBotListStore()
        store.loadPending = pending
        val viewModel = StatusViewModel(store) { ApiResult.Success(serverBody) }

        viewModel.refresh()
        runCurrent()
        assertEquals(listOf(serverEntry), viewModel.bots.value)

        pending.complete(listOf(BotEntry("old-bot", "Old")))
        runCurrent()
        assertEquals(listOf(serverEntry), viewModel.bots.value)
    }

    @Test
    fun storeSaveCancellationIsPropagated() = runTest {
        useStatusTestMain()
        val store = StatusBotListStore()
        store.saveFailure = CancellationException("cancelled")
        val viewModel = StatusViewModel(store) { ApiResult.Success(serverBody) }

        val watcher = launch { viewModel.watch() }
        runCurrent()

        assertEquals(true, watcher.isCancelled)
        assertEquals(listOf(serverEntry), viewModel.bots.value)
    }
}
