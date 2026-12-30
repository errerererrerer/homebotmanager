package com.errerererrerer.homebotmanager.usage

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.errerererrerer.homebotmanager.http.ApiResult
import com.errerererrerer.homebotmanager.status.StatusError
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex

data class UsageState(
    val usage: Usage? = null,
    val loading: Boolean = false,
    val error: StatusError? = null
)

class UsageViewModel(
    private val load: suspend () -> ApiResult
) : ViewModel() {
    private val mutableState = MutableStateFlow(UsageState())
    val state: StateFlow<UsageState> = mutableState
    private val refreshMutex = Mutex()

    fun refresh() {
        viewModelScope.launch { refreshOnce() }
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
                ApiResult.Offline -> {
                    mutableState.value = mutableState.value.copy(error = StatusError.OFFLINE)
                }
                is ApiResult.Refused -> {
                    val error = if (result.status == 401) StatusError.UNPAIRED else StatusError.SERVER
                    mutableState.value = mutableState.value.copy(error = error)
                }
            }
        } finally {
            mutableState.value = mutableState.value.copy(loading = false)
            refreshMutex.unlock()
        }
    }
}
