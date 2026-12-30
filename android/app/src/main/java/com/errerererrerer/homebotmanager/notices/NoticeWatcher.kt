package com.errerererrerer.homebotmanager.notices

import com.errerererrerer.homebotmanager.http.ApiResult
import kotlinx.coroutines.delay

class NoticeWatcher(
    private val store: NoticeStore,
    private val post: suspend (String) -> ApiResult,
    private val show: suspend (List<Notice>) -> Unit
) {
    suspend fun run() {
        var failures = 0
        while (true) {
            val result = post(noticeRequest(store.loadSeen(), 110))
            when (result) {
                is ApiResult.Success -> {
                    val page = parseNoticePage(result.body)
                    if (page == null) {
                        failures = retry(failures)
                    } else {
                        if (page.notices.isNotEmpty()) {
                            show(page.notices)
                        }
                        store.saveSeen(page.seen.toString())
                        failures = 0
                        delay(1_000)
                    }
                }
                ApiResult.Offline -> failures = retry(failures)
                is ApiResult.Refused -> {
                    if (result.status == 401 || result.status == 404) {
                        delay(600_000)
                    } else {
                        if (result.status == 422) {
                            store.saveSeen(null)
                        }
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
