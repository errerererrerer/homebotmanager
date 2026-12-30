package com.errerererrerer.homebotmanager.pairing

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.errerererrerer.homebotmanager.http.parseServerAddress
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch

enum class PairingError {
    INVALID_ADDRESS,
    EMPTY_CODE,
    WRONG_CODE,
    OFFLINE,
    NO_SCREEN_LOCK,
    FAILED
}

data class PairingState(
    val address: String = "",
    val code: String = "",
    val busy: Boolean = false,
    val error: PairingError? = null
)

class PairingViewModel(
    private val service: PairingService,
    private val deviceName: String
) : ViewModel() {
    private val mutableState = MutableStateFlow(PairingState())
    val state: StateFlow<PairingState> = mutableState

    fun setAddress(text: String) {
        val current = mutableState.value
        mutableState.value = current.copy(address = text, error = null)
    }

    fun setCode(text: String) {
        val current = mutableState.value
        mutableState.value = current.copy(code = text, error = null)
    }

    fun pair() {
        val current = mutableState.value
        if (current.busy) return

        val address = parseServerAddress(current.address)
        val code = current.code.trim()
        if (address == null) {
            mutableState.value = current.copy(code = code, error = PairingError.INVALID_ADDRESS)
            return
        }
        if (code.isEmpty()) {
            mutableState.value = current.copy(code = code, error = PairingError.EMPTY_CODE)
            return
        }

        mutableState.value = current.copy(code = code, busy = true, error = null)
        viewModelScope.launch {
            val result = service.pair(address, code, deviceName)
            val latest = mutableState.value
            mutableState.value = latest.copy(
                busy = false,
                error = when (result) {
                    PairingResult.Paired -> null
                    PairingResult.WrongCode -> PairingError.WRONG_CODE
                    PairingResult.Offline -> PairingError.OFFLINE
                    PairingResult.NoScreenLock -> PairingError.NO_SCREEN_LOCK
                    PairingResult.Failed -> PairingError.FAILED
                },
                code = if (result == PairingResult.WrongCode) "" else latest.code
            )
        }
    }
}
