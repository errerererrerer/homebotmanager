package com.errerererrerer.roost.notices

import com.errerererrerer.roost.http.ApiResult
import kotlinx.coroutines.delay

enum class NoticeConnectionState {
    CONNECTING,
    CONNECTED,
    DISCONNECTED
}

class NoticeWatcher(
    private val store: NoticeStore,
    private val post: suspend (String) -> ApiResult,
    private val show: suspend (List<Notice>) -> Unit,
    private val connection: suspend (NoticeConnectionState) -> Unit = {}
) {
    suspend fun run() {
        var failures = 0
        var connectionFailures = 0
        var connectionState = NoticeConnectionState.CONNECTING
        suspend fun updateConnection(next: NoticeConnectionState) {
            if (connectionState == next) return
            connectionState = next
            connection(connectionState)
        }
        suspend fun recordFailure(immediate: Boolean = false) {
            connectionFailures += 1
            if (immediate || connectionFailures >= 3) {
                updateConnection(NoticeConnectionState.DISCONNECTED)
            }
        }
        connection(connectionState)
        while (true) {
            val waitSeconds = if (connectionState == NoticeConnectionState.CONNECTED) 110 else 0
            val result = post(noticeRequest(store.loadSeen(), waitSeconds))
            when (result) {
                is ApiResult.Success -> {
                    val page = parseNoticePage(result.body)
                    if (page == null) {
                        recordFailure()
                        failures = retry(failures)
                    } else {
                        connectionFailures = 0
                        updateConnection(NoticeConnectionState.CONNECTED)
                        if (page.notices.isNotEmpty()) {
                            show(page.notices)
                        }
                        store.saveSeen(page.seen.toString())
                        failures = 0
                        delay(1_000)
                    }
                }
                ApiResult.Offline -> {
                    recordFailure()
                    failures = retry(failures)
                }
                is ApiResult.Refused -> {
                    if (result.status == 401 || result.status == 404) {
                        recordFailure(immediate = true)
                        delay(600_000)
                    } else {
                        if (result.status == 422) {
                            store.saveSeen(null)
                        }
                        recordFailure()
                        failures = retry(failures)
                    }
                }
            }
        }
    }

    private suspend fun retry(failures: Int): Int {
        val delayMillis = when (failures) {
            0 -> 5_000L
            1 -> 10_000L
            2 -> 20_000L
            3 -> 40_000L
            else -> 60_000L
        }
        delay(delayMillis)
        return (failures + 1).coerceAtMost(4)
    }
}
