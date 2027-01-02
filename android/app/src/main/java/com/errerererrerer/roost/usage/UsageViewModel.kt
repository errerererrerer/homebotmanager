package com.errerererrerer.roost.usage

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.errerererrerer.roost.http.ApiResult
import com.errerererrerer.roost.status.StatusError
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

data class UsageState(
    val usage: Usage? = null,
    val loading: Boolean = false,
    val error: StatusError? = null
)

class UsageViewModel(
    private val reset: suspend () -> ApiResult = { ApiResult.Offline },
    private val load: suspend () -> ApiResult
) : ViewModel() {
    private val mutableState = MutableStateFlow(UsageState())
    val state: StateFlow<UsageState> = mutableState
    private val refreshMutex = Mutex()

    fun refresh() {
        viewModelScope.launch { refreshOnce() }
    }

    fun resetMaxima() {
        viewModelScope.launch {
            // An answer that is still on its way would bring the old values back.
            refreshMutex.withLock {
                when (val result = reset()) {
                    is ApiResult.Success -> loadUsage()
                    else -> mutableState.value = mutableState.value.copy(error = errorOf(result))
                }
            }
        }
    }

    suspend fun watch() {
        while (true) {
            coroutineScope {
                launch { delay(3_000) }
                refreshOnce()
            }
        }
    }

    private suspend fun refreshOnce() {
        if (!refreshMutex.tryLock()) return
        try {
            loadUsage()
        } finally {
            refreshMutex.unlock()
        }
    }

    private fun errorOf(result: ApiResult): StatusError = when {
        result == ApiResult.Offline -> StatusError.OFFLINE
        result is ApiResult.Refused && result.status == 401 -> StatusError.UNPAIRED
        else -> StatusError.SERVER
    }

    private suspend fun loadUsage() {
        mutableState.value = mutableState.value.copy(loading = true)
        try {
            when (val result = load()) {
                is ApiResult.Success -> {
                    val usage = parseUsage(result.body)
                    if (usage == null) {
                        mutableState.value = mutableState.value.copy(error = StatusError.SERVER)
                    } else {
                        mutableState.value = mutableState.value.copy(usage = usage, error = null)
                    }
                }
                else -> mutableState.value = mutableState.value.copy(error = errorOf(result))
            }
        } finally {
            mutableState.value = mutableState.value.copy(loading = false)
        }
    }
}
