package com.errerererrerer.roost.notices

import com.errerererrerer.roost.http.ApiResult
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Test

private class WatcherStore(var seen: String? = null) : NoticeStore {
    var enabledValue: Boolean = false
    val savedValues = mutableListOf<String?>()
    val events = mutableListOf<String>()

    override suspend fun enabled(): Boolean = enabledValue

    override suspend fun setEnabled(enabled: Boolean) {
        enabledValue = enabled
        seen = null
    }

    override suspend fun loadSeen(): String? = seen

    override suspend fun saveSeen(seen: String?) {
        savedValues += seen
        events += "save"
        this.seen = seen
    }

    override suspend fun clear() {
        seen = null
        events += "clear"
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class NoticeWatcherTest {
    private val savedSeen = "{\"chats\":{\"bot-one\":\"cursor\"},\"orders\":{}}"
    private val pageWithNotice = "{\"seen\":$savedSeen,\"notices\":[" +
        "{\"kind\":\"reply\",\"id\":\"job-1\",\"bot\":\"bot-one\",\"text\":\"hello\"}]}"
    private val emptyPage = "{\"seen\":{\"chats\":{},\"orders\":{}},\"notices\":[]}"
    private val expectedNotice = Notice(NoticeKind.REPLY, "job-1", "bot-one", "hello")

    @Test
    fun showsBeforeSavingAndNextRequestUsesSavedCursor() = runTest {
        val store = WatcherStore()
        val requests = mutableListOf<String>()
        val shown = mutableListOf<List<Notice>>()
        val responses = ArrayDeque<ApiResult>()
        responses += ApiResult.Success(pageWithNotice)
        responses += ApiResult.Offline
        val watcher = NoticeWatcher(
            store,
            post = { body ->
                requests += body
                responses.removeFirst()
            },
            show = { notices ->
                shown += notices
                store.events += "show"
            }
        )
        val job = launch { watcher.run() }
        runCurrent()
        assertEquals(listOf("show", "save"), store.events)
        assertEquals(listOf(listOf(expectedNotice)), shown)
        assertEquals(listOf(savedSeen), store.savedValues)
        assertEquals(listOf("{\"seen\":null,\"wait\":0}"), requests)

        advanceTimeBy(1_000)
        runCurrent()
        assertEquals(
            listOf(
                "{\"seen\":null,\"wait\":0}",
                "{\"seen\":$savedSeen,\"wait\":110}"
            ),
            requests
        )
        job.cancel()
        runCurrent()
        assertEquals(2, requests.size)
    }
    @Test
    fun emptyNoticeListDoesNotCallShow() = runTest {
        val store = WatcherStore()
        val shown = mutableListOf<List<Notice>>()
        val watcher = NoticeWatcher(
            store,
            post = { ApiResult.Success(emptyPage) },
            show = { shown += it }
        )
        val job = launch { watcher.run() }
        runCurrent()
        assertEquals(emptyList<List<Notice>>(), shown)
        assertEquals(listOf("{\"chats\":{},\"orders\":{}}"), store.savedValues)
        assertEquals(listOf("save"), store.events)
        job.cancel()
        runCurrent()
    }
    @Test
    fun validEmptyPageConnectsImmediatelyAndNextRequestWaits110() = runTest {
        val store = WatcherStore()
        val requests = mutableListOf<String>()
        val states = mutableListOf<NoticeConnectionState>()
        val responses = ArrayDeque<ApiResult>()
        responses += ApiResult.Success(emptyPage)
        val watcher = NoticeWatcher(
            store,
            post = { body ->
                requests += body
                if (responses.isEmpty()) ApiResult.Offline else responses.removeFirst()
            },
            show = { _ -> },
            connection = { states += it }
        )
        val job = launch { watcher.run() }
        runCurrent()

        assertEquals(
            listOf(NoticeConnectionState.CONNECTING, NoticeConnectionState.CONNECTED),
            states
        )
        assertEquals(listOf("{\"seen\":null,\"wait\":0}"), requests)

        advanceTimeBy(1_000)
        runCurrent()
        assertEquals(
            listOf(
                "{\"seen\":null,\"wait\":0}",
                "{\"seen\":{\"chats\":{},\"orders\":{}},\"wait\":110}"
            ),
            requests
        )
        assertEquals(
            listOf(NoticeConnectionState.CONNECTING, NoticeConnectionState.CONNECTED),
            states
        )
        job.cancel()
        runCurrent()
    }

    @Test
    fun thirdFailureDisconnectsAndRecoveryResetsCounter() = runTest {
        val store = WatcherStore()
        val requests = mutableListOf<String>()
        val states = mutableListOf<NoticeConnectionState>()
        val responses = ArrayDeque<ApiResult>()
        repeat(3) { responses += ApiResult.Offline }
        responses += ApiResult.Success(emptyPage)
        val watcher = NoticeWatcher(
            store,
            post = { body ->
                requests += body
                if (responses.isEmpty()) ApiResult.Offline else responses.removeFirst()
            },
            show = { _ -> },
            connection = { states += it }
        )
        val job = launch { watcher.run() }
        runCurrent()
        assertEquals(listOf(NoticeConnectionState.CONNECTING), states)

        advanceTimeBy(5_000)
        runCurrent()
        assertEquals(listOf(NoticeConnectionState.CONNECTING), states)

        advanceTimeBy(10_000)
        runCurrent()
        assertEquals(
            listOf(NoticeConnectionState.CONNECTING, NoticeConnectionState.DISCONNECTED),
            states
        )

        advanceTimeBy(20_000)
        runCurrent()
        assertEquals(
            listOf(
                NoticeConnectionState.CONNECTING,
                NoticeConnectionState.DISCONNECTED,
                NoticeConnectionState.CONNECTED
            ),
            states
        )
        advanceTimeBy(1_000)
        runCurrent()
        assertEquals(
            listOf(
                "{\"seen\":null,\"wait\":0}",
                "{\"seen\":null,\"wait\":0}",
                "{\"seen\":null,\"wait\":0}",
                "{\"seen\":null,\"wait\":0}",
                "{\"seen\":{\"chats\":{},\"orders\":{}},\"wait\":110}"
            ),
            requests
        )
        job.cancel()
        runCurrent()
    }

    @Test
    fun connectedFailuresDisconnectOnThirdAndSingleFailureRecoveryDoesNotRepeat() = runTest {
        val store = WatcherStore()
        val requests = mutableListOf<String>()
        val states = mutableListOf<NoticeConnectionState>()
        val responses = ArrayDeque<ApiResult>()
        responses += ApiResult.Success(emptyPage)
        repeat(3) { responses += ApiResult.Offline }
        responses += ApiResult.Success(emptyPage)
        responses += ApiResult.Offline
        responses += ApiResult.Success(emptyPage)
        val watcher = NoticeWatcher(
            store,
            post = { body ->
                requests += body
                if (responses.isEmpty()) ApiResult.Offline else responses.removeFirst()
            },
            show = { _ -> },
            connection = { states += it }
        )
        val job = launch { watcher.run() }
        runCurrent()
        assertEquals(
            listOf(NoticeConnectionState.CONNECTING, NoticeConnectionState.CONNECTED),
            states
        )

        advanceTimeBy(1_000)
        runCurrent()
        advanceTimeBy(5_000)
        runCurrent()
        assertEquals(
            listOf(NoticeConnectionState.CONNECTING, NoticeConnectionState.CONNECTED),
            states
        )

        advanceTimeBy(10_000)
        runCurrent()
        assertEquals(
            listOf(
                NoticeConnectionState.CONNECTING,
                NoticeConnectionState.CONNECTED,
                NoticeConnectionState.DISCONNECTED
            ),
            states
        )

        advanceTimeBy(20_000)
        runCurrent()
        assertEquals(
            listOf(
                NoticeConnectionState.CONNECTING,
                NoticeConnectionState.CONNECTED,
                NoticeConnectionState.DISCONNECTED,
                NoticeConnectionState.CONNECTED
            ),
            states
        )

        advanceTimeBy(1_000)
        runCurrent()
        assertEquals(6, requests.size)
        advanceTimeBy(5_000)
        runCurrent()
        assertEquals(7, requests.size)
        assertEquals(
            listOf(
                NoticeConnectionState.CONNECTING,
                NoticeConnectionState.CONNECTED,
                NoticeConnectionState.DISCONNECTED,
                NoticeConnectionState.CONNECTED
            ),
            states
        )
        assertEquals(
            listOf(0, 110, 110, 110, 0, 110, 110),
            requests.map { it.substringAfterLast("\"wait\":").removeSuffix("}").toInt() }
        )
        job.cancel()
        runCurrent()
    }

    @Test
    fun offlineBackoffReachesFiveTenTwentyFortyAndSixtySeconds() = runTest {
        val store = WatcherStore()
        val requestTimes = mutableListOf<Long>()
        val shown = mutableListOf<List<Notice>>()
        val watcher = NoticeWatcher(
            store,
            post = {
                requestTimes += testScheduler.currentTime
                ApiResult.Offline
            },
            show = { shown += it }
        )
        val job = launch { watcher.run() }
        runCurrent()
        advanceTimeBy(5_000)
        runCurrent()
        advanceTimeBy(10_000)
        runCurrent()
        advanceTimeBy(20_000)
        runCurrent()
        advanceTimeBy(40_000)
        runCurrent()
        advanceTimeBy(60_000)
        runCurrent()
        advanceTimeBy(60_000)
        runCurrent()
        assertEquals(listOf(0L, 5_000L, 15_000L, 35_000L, 75_000L, 135_000L, 195_000L), requestTimes)
        assertEquals(emptyList<List<Notice>>(), shown)
        job.cancel()
        runCurrent()
    }
    @Test
    fun goodResponseResetsBackoff() = runTest {
        val store = WatcherStore()
        val requestTimes = mutableListOf<Long>()
        val responses = ArrayDeque<ApiResult>()
        responses += ApiResult.Offline
        responses += ApiResult.Success(emptyPage)
        responses += ApiResult.Offline
        responses += ApiResult.Offline
        val watcher = NoticeWatcher(
            store,
            post = {
                requestTimes += testScheduler.currentTime
                if (responses.isEmpty()) ApiResult.Offline else responses.removeFirst()
            },
            show = { _ -> }
        )
        val job = launch { watcher.run() }
        runCurrent()
        advanceTimeBy(5_000)
        runCurrent()
        advanceTimeBy(1_000)
        runCurrent()
        advanceTimeBy(5_000)
        runCurrent()
        advanceTimeBy(10_000)
        runCurrent()
        assertEquals(listOf(0L, 5_000L, 6_000L, 11_000L, 21_000L), requestTimes)
        assertEquals(listOf("{\"chats\":{},\"orders\":{}}"), store.savedValues)
        job.cancel()
        runCurrent()
    }
    @Test
    fun refusalsUpdateConnectionAndKeepExistingDelays() = runTest {
        for (status in listOf(401, 404, 422)) {
            val start = testScheduler.currentTime
            val store = WatcherStore(savedSeen)
            val requestTimes = mutableListOf<Long>()
            val requests = mutableListOf<String>()
            val states = mutableListOf<NoticeConnectionState>()
            val watcher = NoticeWatcher(
                store,
                post = { body ->
                    requestTimes += testScheduler.currentTime - start
                    requests += body
                    ApiResult.Refused(status, "")
                },
                show = { _ -> },
                connection = { states += it }
            )
            val job = launch { watcher.run() }
            runCurrent()

            if (status == 422) {
                assertEquals(listOf(NoticeConnectionState.CONNECTING), states)
                assertEquals(listOf<String?>(null), store.savedValues)
                assertEquals(listOf("{\"seen\":$savedSeen,\"wait\":0}"), requests)
                advanceTimeBy(5_000)
                runCurrent()
                assertEquals(listOf(NoticeConnectionState.CONNECTING), states)
                advanceTimeBy(10_000)
                runCurrent()
                assertEquals(
                    listOf(NoticeConnectionState.CONNECTING, NoticeConnectionState.DISCONNECTED),
                    states
                )
                assertEquals(listOf(0L, 5_000L, 15_000L), requestTimes)
                assertEquals(
                    listOf(
                        "{\"seen\":$savedSeen,\"wait\":0}",
                        "{\"seen\":null,\"wait\":0}",
                        "{\"seen\":null,\"wait\":0}"
                    ),
                    requests
                )
            } else {
                assertEquals(
                    listOf(NoticeConnectionState.CONNECTING, NoticeConnectionState.DISCONNECTED),
                    states
                )
                assertEquals(listOf("{\"seen\":$savedSeen,\"wait\":0}"), requests)
                advanceTimeBy(600_000)
                runCurrent()
                assertEquals(listOf(0L, 600_000L), requestTimes)
                assertEquals(
                    listOf(
                        "{\"seen\":$savedSeen,\"wait\":0}",
                        "{\"seen\":$savedSeen,\"wait\":0}"
                    ),
                    requests
                )
                assertEquals(
                    listOf(NoticeConnectionState.CONNECTING, NoticeConnectionState.DISCONNECTED),
                    states
                )
            }
            job.cancel()
            runCurrent()
        }
    }

    @Test
    fun unauthorizedAndMissingWaitTenMinutes() = runTest {
        for (status in listOf(401, 404)) {
            val start = testScheduler.currentTime
            val requestTimes = mutableListOf<Long>()
            val watcher = NoticeWatcher(
                WatcherStore(),
                post = {
                    requestTimes += testScheduler.currentTime
                    ApiResult.Refused(status, "")
                },
                show = { _ -> }
            )

            val job = launch { watcher.run() }
            runCurrent()
            advanceTimeBy(600_000)
            runCurrent()

            assertEquals(listOf(0L, 600_000L), requestTimes.map { it - start })
            job.cancel()
            runCurrent()
        }
    }
    @Test
    fun unprocessableResponseClearsSeenBeforeNormalBackoff() = runTest {
        val saved = "{\"chats\":{},\"orders\":{}}"
        val store = WatcherStore(saved)
        val requests = mutableListOf<String>()
        val responses = ArrayDeque<ApiResult>()
        responses += ApiResult.Refused(422, "")
        responses += ApiResult.Offline
        val watcher = NoticeWatcher(
            store,
            post = {
                requests += it
                responses.removeFirst()
            },
            show = { _ -> }
        )
        val job = launch { watcher.run() }
        runCurrent()
        assertEquals(listOf<String?>(null), store.savedValues)
        assertEquals(listOf("{\"seen\":$saved,\"wait\":0}"), requests)

        advanceTimeBy(5_000)
        runCurrent()
        assertEquals(
            listOf("{\"seen\":$saved,\"wait\":0}", "{\"seen\":null,\"wait\":0}"),
            requests
        )
        job.cancel()
        runCurrent()
    }
    @Test
    fun malformedAndOtherRefusalsUseNormalBackoff() = runTest {
        val requestTimes = mutableListOf<Long>()
        val states = mutableListOf<NoticeConnectionState>()
        val responses = ArrayDeque<ApiResult>()
        responses += ApiResult.Success("not JSON")
        responses += ApiResult.Refused(500, "")
        responses += ApiResult.Offline
        val watcher = NoticeWatcher(
            WatcherStore(),
            post = {
                requestTimes += testScheduler.currentTime
                if (responses.isEmpty()) ApiResult.Offline else responses.removeFirst()
            },
            show = { _ -> },
            connection = { states += it }
        )
        val job = launch { watcher.run() }
        runCurrent()
        assertEquals(listOf(NoticeConnectionState.CONNECTING), states)
        advanceTimeBy(5_000)
        runCurrent()
        assertEquals(listOf(NoticeConnectionState.CONNECTING), states)
        advanceTimeBy(10_000)
        runCurrent()
        assertEquals(
            listOf(NoticeConnectionState.CONNECTING, NoticeConnectionState.DISCONNECTED),
            states
        )
        advanceTimeBy(20_000)
        runCurrent()
        assertEquals(listOf(0L, 5_000L, 15_000L, 35_000L), requestTimes)
        job.cancel()
        runCurrent()
    }
    @Test
    fun cancellationStopsInflightLoop() = runTest {
        val pending = CompletableDeferred<ApiResult>()
        var requests = 0
        val watcher = NoticeWatcher(
            WatcherStore(),
            post = {
                requests += 1
                pending.await()
            },
            show = { _ -> }
        )
        val job = launch { watcher.run() }
        runCurrent()
        assertEquals(1, requests)

        job.cancel()
        runCurrent()
        assertEquals(true, job.isCancelled)
        advanceTimeBy(600_000)
        runCurrent()
        assertEquals(1, requests)
    }
}
