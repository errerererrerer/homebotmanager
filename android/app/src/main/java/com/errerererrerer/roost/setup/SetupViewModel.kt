package com.errerererrerer.roost.setup

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.errerererrerer.roost.approvals.ApprovalError
import com.errerererrerer.roost.approvals.ApprovedResult
import com.errerererrerer.roost.approvals.sendApproved
import com.errerererrerer.roost.http.ApiResult
import com.errerererrerer.roost.http.SignedClient
import com.errerererrerer.roost.security.UnlockResult
import java.security.Signature
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.withTimeoutOrNull

internal const val SETUP_PATH = "/v1/setup"
private const val QUIET_INTERVAL = 15_000L
private const val BUSY_INTERVAL = 2_000L

data class SetupState(
    val setup: Setup? = null,
    val loading: Boolean = false,
    val sending: Boolean = false,
    val unavailable: Boolean = false,
    val error: ApprovalError? = null
)

/** Shows the bots, repositories and keys of the PC and sends what the owner wants to change. */
class SetupViewModel(private val client: SignedClient) : ViewModel() {
    private val mutableState = MutableStateFlow(SetupState())
    val state: StateFlow<SetupState> = mutableState
    private val refreshMutex = Mutex()
    private val wake = Channel<Unit>(Channel.CONFLATED)

    fun refresh() {
        viewModelScope.launch { refreshOnce() }
    }

    /** Asks often while the PC works on a request, and seldom otherwise. */
    suspend fun watch() {
        while (true) {
            refreshOnce()
            val busy = mutableState.value.setup?.busy == true
            withTimeoutOrNull(if (busy) BUSY_INTERVAL else QUIET_INTERVAL) { wake.receive() }
        }
    }

    private suspend fun refreshOnce() {
        if (!refreshMutex.tryLock()) return
        mutableState.update { it.copy(loading = true) }
        try {
            val result = client.get(SETUP_PATH)
            val setup = (result as? ApiResult.Success)?.let { parseSetup(it.body) }
            mutableState.update { current ->
                when {
                    setup != null && setup.available ->
                        current.copy(setup = setup, unavailable = false, error = null)
                    setup != null || result is ApiResult.Refused && result.status == 404 ->
                        current.copy(setup = null, unavailable = true, error = null)
                    result is ApiResult.Offline -> current.copy(error = ApprovalError.OFFLINE)
                    result is ApiResult.Refused && result.status == 401 ->
                        current.copy(error = ApprovalError.UNPAIRED)
                    else -> current.copy(error = ApprovalError.SERVER)
                }
            }
        } finally {
            mutableState.update { it.copy(loading = false) }
            refreshMutex.unlock()
        }
    }

    fun send(command: SetupCommand, unlock: suspend (Signature) -> UnlockResult) {
        if (mutableState.value.sending) return
        mutableState.update { it.copy(sending = true, error = null) }
        viewModelScope.launch {
            try {
                when (val result = client.sendApproved(SETUP_PATH, command.body(), unlock)) {
                    ApprovedResult.Cancelled -> Unit
                    ApprovedResult.Sent -> {
                        refreshOnce()
                        wake.trySend(Unit)
                    }
                    is ApprovedResult.Failed -> mutableState.update { it.copy(error = result.error) }
                }
            } finally {
                mutableState.update { it.copy(sending = false) }
            }
        }
    }
}
