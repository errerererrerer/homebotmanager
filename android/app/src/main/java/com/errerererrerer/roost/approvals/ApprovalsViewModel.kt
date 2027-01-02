package com.errerererrerer.roost.approvals

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.errerererrerer.roost.http.ApiResult
import com.errerererrerer.roost.http.SignedClient
import com.errerererrerer.roost.security.UnlockResult
import java.security.Signature
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex

data class ApprovalsState(
    val questions: Questions? = null,
    val loading: Boolean = false,
    val deciding: String? = null,
    val sent: Map<String, Decision> = emptyMap(),
    val error: ApprovalError? = null
)

/** Errors after which the list is read again, because the question on the screen is out of date. */
private val outdatedErrors = setOf(ApprovalError.CHANGED, ApprovalError.GONE, ApprovalError.ALREADY_DECIDED)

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
        val keptError = mutableState.value.error.takeIf { !manual && it in outdatedErrors }
        try {
            val result = client.get("/v1/decisions")
            val questions = (result as? ApiResult.Success)?.let { parseQuestions(it.body) }
            val error = when {
                questions != null -> null
                result is ApiResult.Offline -> ApprovalError.OFFLINE
                result is ApiResult.Refused && result.status == 401 -> ApprovalError.UNPAIRED
                else -> ApprovalError.SERVER
            }
            mutableState.update {
                it.copy(questions = questions ?: it.questions, error = keptError ?: error)
            }
        } finally {
            mutableState.update { it.copy(loading = false) }
            refreshMutex.unlock()
        }
    }

    fun decide(
        question: Question,
        decision: Decision,
        unlock: suspend (Signature) -> UnlockResult
    ) {
        if (mutableState.value.deciding != null) return
        val body = decisionBody(question, decision)
        mutableState.update { it.copy(deciding = question.id, error = null) }
        viewModelScope.launch {
            try {
                when (val result = client.sendApproved("/v1/decisions/${question.id}", body, unlock)) {
                    ApprovedResult.Cancelled -> Unit
                    ApprovedResult.Sent -> {
                        mutableState.update { it.copy(sent = it.sent + (question.id to decision)) }
                        refreshOnce(manual = false)
                    }
                    is ApprovedResult.Failed -> {
                        mutableState.update { it.copy(error = result.error) }
                        if (result.error in outdatedErrors) refreshOnce(manual = false)
                    }
                }
            } finally {
                mutableState.update { it.copy(deciding = null) }
            }
        }
    }
}
