package com.errerererrerer.roost.approvals

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.errerererrerer.roost.http.SignedClient
import com.errerererrerer.roost.security.UnlockResult
import java.security.Signature
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** The longest note that the server takes. */
const val MAX_NOTE_LENGTH = 2000

enum class SteerAction(val wireName: String) {
    STOP("stop"),
    NOTE("note")
}

sealed interface SteerState {
    data object Idle : SteerState
    data object Sending : SteerState
    data class Sent(val order: String, val action: SteerAction) : SteerState
    data class Failed(val error: ApprovalError) : SteerState
}

fun steerBody(order: String, action: SteerAction, note: String): String = JsonObject(
    mapOf(
        "order" to JsonPrimitive(order),
        "action" to JsonPrimitive(action.wireName),
        "text" to JsonPrimitive(if (action == SteerAction.NOTE) note.trim() else "")
    )
).toString()

/** Stops the running order after its current step, or leaves a note for the coder. */
class SteerViewModel(private val client: SignedClient) : ViewModel() {
    private val mutableState = MutableStateFlow<SteerState>(SteerState.Idle)
    val state: StateFlow<SteerState> = mutableState

    fun send(
        order: String,
        action: SteerAction,
        note: String = "",
        unlock: suspend (Signature) -> UnlockResult
    ) {
        if (mutableState.value == SteerState.Sending) return
        if (action == SteerAction.NOTE && note.isBlank()) return
        mutableState.value = SteerState.Sending
        viewModelScope.launch {
            val result = client.sendApproved("/v1/steer", steerBody(order, action, note), unlock)
            mutableState.value = when (result) {
                ApprovedResult.Cancelled -> SteerState.Idle
                ApprovedResult.Sent -> SteerState.Sent(order, action)
                is ApprovedResult.Failed -> SteerState.Failed(result.error)
            }
        }
    }
}
