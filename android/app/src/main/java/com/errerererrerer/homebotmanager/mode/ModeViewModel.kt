package com.errerererrerer.homebotmanager.mode

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.errerererrerer.homebotmanager.http.ApiResult
import com.errerererrerer.homebotmanager.http.SignedClient
import com.errerererrerer.homebotmanager.security.UnlockResult
import java.security.Signature
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

sealed interface ModeState {
    data object Idle : ModeState
    data object Unlocking : ModeState
    data class Switching(val mode: String, val offline: Boolean = false) : ModeState
    data class Done(val mode: String) : ModeState
    data class Failed(val error: ModeError, val reason: String? = null) : ModeState
}

enum class ModeError {
    NO_KEY,
    UNLOCK_UNAVAILABLE,
    OFFLINE,
    BUSY,
    UNPAIRED,
    SCRIPT,
    FORGOTTEN,
    SERVER
}

class ModeViewModel(private val client: SignedClient) : ViewModel() {
    private val mutableState = MutableStateFlow<ModeState>(ModeState.Idle)
    val state: StateFlow<ModeState> = mutableState
    private var activeSwitch: kotlinx.coroutines.Job? = null

    fun switchTo(mode: String, unlock: suspend (Signature) -> UnlockResult) {
        require(mode.isNotEmpty())
        if (activeSwitch?.isActive == true) return

        mutableState.value = ModeState.Unlocking
        activeSwitch = viewModelScope.launch {
            val signature = client.approvalSignature()
            if (signature == null) {
                mutableState.value = ModeState.Failed(ModeError.NO_KEY)
                return@launch
            }
            when (val unlocked = unlock(signature)) {
                UnlockResult.Cancelled -> mutableState.value = ModeState.Idle
                UnlockResult.Unavailable ->
                    mutableState.value = ModeState.Failed(ModeError.UNLOCK_UNAVAILABLE)
                is UnlockResult.Unlocked -> startSwitch(mode, unlocked.signature)
            }
        }
    }

    fun dismiss() {
        when (mutableState.value) {
            ModeState.Idle, ModeState.Unlocking, is ModeState.Switching -> Unit
            is ModeState.Done, is ModeState.Failed -> mutableState.value = ModeState.Idle
        }
    }

    private suspend fun startSwitch(mode: String, signature: Signature) {
        mutableState.value = ModeState.Switching(mode)
        val body = JsonObject(mapOf("mode" to JsonPrimitive(mode))).toString()
        when (val result = client.postApproved("/v1/mode", body, signature)) {
            is ApiResult.Success -> {
                val started = parseJobStarted(result.body)
                if (started == null) {
                    mutableState.value = ModeState.Failed(ModeError.SERVER)
                } else {
                    poll(mode, started.jobId)
                }
            }
            ApiResult.Offline -> mutableState.value = ModeState.Failed(ModeError.OFFLINE)
            is ApiResult.Refused -> {
                val error = when (result.status) {
                    409 -> ModeError.BUSY
                    401 -> ModeError.UNPAIRED
                    else -> ModeError.SERVER
                }
                mutableState.value = ModeState.Failed(error)
            }
        }
    }

    private suspend fun poll(mode: String, jobId: String) {
        while (true) {
            when (val result = client.get("/v1/mode/$jobId")) {
                is ApiResult.Success -> {
                    val job = parseModeJob(result.body)
                    if (job == null) {
                        mutableState.value = ModeState.Failed(ModeError.SERVER)
                        return
                    }
                    when (job.status) {
                        "done" -> {
                            mutableState.value = ModeState.Done(mode)
                            return
                        }
                        "failed" -> {
                            mutableState.value = ModeState.Failed(
                                ModeError.SCRIPT,
                                job.reason ?: job.detail
                            )
                            return
                        }
                        else -> mutableState.value = ModeState.Switching(mode)
                    }
                }
                ApiResult.Offline ->
                    mutableState.value = ModeState.Switching(mode, offline = true)
                is ApiResult.Refused -> {
                    val error = when (result.status) {
                        401 -> ModeError.UNPAIRED
                        404 -> ModeError.FORGOTTEN
                        else -> ModeError.SERVER
                    }
                    mutableState.value = ModeState.Failed(error)
                    return
                }
            }
            delay(3_000)
        }
    }
}
