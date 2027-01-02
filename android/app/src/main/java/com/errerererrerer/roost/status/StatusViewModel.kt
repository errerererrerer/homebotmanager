package com.errerererrerer.roost.status

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.errerererrerer.roost.http.ApiResult
import com.errerererrerer.roost.home.HomeTab
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex

enum class StatusError {
    OFFLINE,
    UNPAIRED,
    SERVER
}

data class StatusState(
    val status: ServerStatus? = null,
    val loading: Boolean = false,
    val error: StatusError? = null,
    val versionProblem: VersionProblem? = null
)

internal fun statusInterval(tab: HomeTab): Long = when (tab) {
    HomeTab.STATUS -> 5_000
    HomeTab.CHAT, HomeTab.APPROVALS, HomeTab.USAGE -> 15_000
}

class StatusViewModel(
    private val store: BotListStore? = null,
    private val appVersion: String? = null,
    private val load: suspend () -> ApiResult
) : ViewModel() {
    private val mutableState = MutableStateFlow(StatusState())
    val state: StateFlow<StatusState> = mutableState
    private val mutableBots = MutableStateFlow<List<BotEntry>>(emptyList())
    val bots: StateFlow<List<BotEntry>> = mutableBots
    private val refreshMutex = Mutex()
    private var serverListReceived = false

    init {
        val savedStore = store
        if (savedStore != null) {
            viewModelScope.launch {
                try {
                    val saved = savedStore.load()
                    if (!serverListReceived) {
                        mutableBots.value = saved
                    }
                } catch (e: CancellationException) {
                    throw e
                } catch (_: Exception) {
                    // A saved-list read failure must not stop status refresh.
                }
            }
        }
    }

    fun refresh() {
        viewModelScope.launch(start = CoroutineStart.UNDISPATCHED) { refreshOnce() }
    }

    suspend fun watch(intervalMillis: Long = 15_000) {
        while (true) {
            refreshOnce()
            delay(intervalMillis)
        }
    }

    private suspend fun updateBots(status: ServerStatus) {
        val entries = status.botEntries()
        serverListReceived = true
        // No valid name among bots is an error; no bots at all means that the owner has removed them.
        if (entries.isEmpty() && status.bots.isNotEmpty() || entries == mutableBots.value) return

        mutableBots.value = entries
        try {
            store?.save(entries)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // A saved-list write failure must not change status or stop refresh.
        }
    }

    private suspend fun refreshOnce() {
        if (!refreshMutex.tryLock()) return
        mutableState.value = mutableState.value.copy(loading = true)
        try {
            when (val result = load()) {
                is ApiResult.Success -> {
                    val status = parseStatus(result.body)
                    val problem = checkVersions(result.body, appVersion)
                    if (status == null) {
                        mutableState.value = mutableState.value.copy(
                            error = StatusError.SERVER,
                            versionProblem = problem
                        )
                    } else {
                        mutableState.value = mutableState.value.copy(
                            status = status,
                            error = null,
                            versionProblem = problem
                        )
                        updateBots(status)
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
