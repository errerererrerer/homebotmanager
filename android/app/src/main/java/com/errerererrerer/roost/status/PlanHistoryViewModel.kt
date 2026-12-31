package com.errerererrerer.roost.status

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.errerererrerer.roost.http.ApiResult
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

enum class PlanHistoryError {
    OFFLINE,
    SERVER
}

data class PlanHistoryState(
    val orders: List<PlanOrder> = emptyList(),
    val loading: Boolean = false,
    val more: Boolean = false,
    val error: PlanHistoryError? = null,
    val unavailable: Boolean = false
)

private data class HistoryRequest(
    val before: String?,
    val older: Boolean
)

class PlanHistoryViewModel(
    private val load: suspend (String?) -> ApiResult
) : ViewModel() {
    private val mutableState = MutableStateFlow(PlanHistoryState())
    val state: StateFlow<PlanHistoryState> = mutableState
    private var nextBefore: String? = null
    private var lastRequest: HistoryRequest? = null
    private var requestInFlight = false

    fun open() {
        request(before = null, older = false)
    }

    fun loadOlder() {
        val current = mutableState.value
        val cursor = nextBefore
        if (current.loading || current.unavailable || !current.more || cursor == null) return
        request(before = cursor, older = true)
    }

    fun retry() {
        val pending = lastRequest
        if (pending == null) {
            open()
        } else {
            request(before = pending.before, older = pending.older)
        }
    }

    private fun request(before: String?, older: Boolean) {
        if (requestInFlight) return
        requestInFlight = true
        lastRequest = HistoryRequest(before, older)
        mutableState.update { it.copy(loading = true, error = null, unavailable = false) }
        viewModelScope.launch {
            try {
                when (val result = load(before)) {
                    is ApiResult.Success -> {
                        val page = parsePlanHistory(result.body)
                        if (page == null) {
                            mutableState.update { it.copy(error = PlanHistoryError.SERVER) }
                        } else {
                            nextBefore = page.nextBefore
                            mutableState.update { current ->
                                val orders = if (older) {
                                    (current.orders + page.orders).distinctBy { order -> order.id }
                                } else {
                                    page.orders.distinctBy { order -> order.id }
                                }
                                current.copy(orders = orders, more = page.more, error = null, unavailable = false)
                            }
                        }
                    }
                    ApiResult.Offline -> mutableState.update {
                        it.copy(error = PlanHistoryError.OFFLINE, unavailable = false)
                    }
                    is ApiResult.Refused -> {
                        if (result.status == 404) {
                            mutableState.update { it.copy(error = null, unavailable = true) }
                        } else {
                            mutableState.update { it.copy(error = PlanHistoryError.SERVER, unavailable = false) }
                        }
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                mutableState.update { it.copy(error = PlanHistoryError.SERVER) }
            } finally {
                requestInFlight = false
                mutableState.update { it.copy(loading = false) }
            }
        }
    }
}
