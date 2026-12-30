package com.errerererrerer.homebotmanager.approvals

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.errerererrerer.homebotmanager.http.ApiResult
import com.errerererrerer.homebotmanager.http.SignedClient
import com.errerererrerer.homebotmanager.security.UnlockResult
import java.security.Signature
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex

enum class ApprovalError {
    OFFLINE,
    UNPAIRED,
    SERVER,
    NO_KEY,
    UNLOCK_UNAVAILABLE,
    CHANGED,
    GONE,
    ALREADY_DECIDED
}

data class ApprovalsState(
    val orders: List<Order>? = null,
    val loading: Boolean = false,
    val deciding: String? = null,
    val sent: Map<String, Decision> = emptyMap(),
    val error: ApprovalError? = null
)

class ApprovalsViewModel(private val client: SignedClient) : ViewModel() {
    private val mutableState = MutableStateFlow(ApprovalsState())
    val state: StateFlow<ApprovalsState> = mutableState
    private val refreshMutex = Mutex()

    fun refresh() {
        viewModelScope.launch { refreshOnce(manual = true) }
    }

    suspend fun watch() {
        while (true) {
            refreshOnce(manual = false)
            delay(15_000)
        }
    }

    private suspend fun refreshOnce(manual: Boolean) {
        if (!refreshMutex.tryLock()) return
        mutableState.update { it.copy(loading = true) }
        val previousError = mutableState.value.error
        val retainDecisionError = !manual &&
            (previousError == ApprovalError.CHANGED || previousError == ApprovalError.GONE)
        try {
            when (val result = client.get("/v1/approvals")) {
                is ApiResult.Success -> {
                    val orders = parseOrders(result.body)
                    if (orders == null) {
                        mutableState.update {
                            it.copy(error = if (retainDecisionError) previousError else ApprovalError.SERVER)
                        }
                    } else {
                        mutableState.update {
                            it.copy(
                                orders = orders,
                                error = if (retainDecisionError) previousError else null
                            )
                        }
                    }
                }
                ApiResult.Offline -> mutableState.update {
                    it.copy(error = if (retainDecisionError) previousError else ApprovalError.OFFLINE)
                }
                is ApiResult.Refused -> mutableState.update {
                    val error = if (result.status == 401) ApprovalError.UNPAIRED else ApprovalError.SERVER
                    it.copy(error = if (retainDecisionError) previousError else error)
                }
            }
        } finally {
            mutableState.update { it.copy(loading = false) }
            refreshMutex.unlock()
        }
    }

    fun decide(
        order: Order,
        decision: Decision,
        unlock: suspend (Signature) -> UnlockResult
    ) {
        if (mutableState.value.deciding != null) return
        val body = decisionBody(order, decision)
        mutableState.update { it.copy(deciding = order.id, error = null) }
        viewModelScope.launch {
            try {
                val signature = client.approvalSignature()
                if (signature == null) {
                    mutableState.update { it.copy(error = ApprovalError.NO_KEY) }
                    return@launch
                }
                when (val unlocked = unlock(signature)) {
                    UnlockResult.Cancelled -> Unit
                    UnlockResult.Unavailable -> mutableState.update {
                        it.copy(error = ApprovalError.UNLOCK_UNAVAILABLE)
                    }
                    is UnlockResult.Unlocked -> {
                        when (val result = client.postApproved("/v1/approvals/${order.id}", body, unlocked.signature)) {
                            is ApiResult.Success -> mutableState.update {
                                it.copy(sent = it.sent + (order.id to decision), error = null)
                            }
                            ApiResult.Offline -> mutableState.update {
                                it.copy(error = ApprovalError.OFFLINE)
                            }
                            is ApiResult.Refused -> {
                                val error = decisionError(result)
                                mutableState.update { it.copy(error = error) }
                                if (error == ApprovalError.CHANGED || error == ApprovalError.GONE) {
                                    refreshOnce(manual = false)
                                }
                            }
                        }
                    }
                }
            } finally {
                mutableState.update { it.copy(deciding = null) }
            }
        }
    }

    private fun decisionError(result: ApiResult.Refused): ApprovalError = when {
        result.status == 409 && result.detail == "order changed" -> ApprovalError.CHANGED
        result.status == 409 && result.detail == "already decided" -> ApprovalError.ALREADY_DECIDED
        result.status == 409 && result.detail == "not waiting" -> ApprovalError.GONE
        result.status == 404 -> ApprovalError.GONE
        result.status == 401 -> ApprovalError.UNPAIRED
        else -> ApprovalError.SERVER
    }
}
