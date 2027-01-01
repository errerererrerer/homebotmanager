package com.errerererrerer.roost.commits

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.errerererrerer.roost.http.ApiResult
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class CommitListState(
    val commits: List<CommitSummary> = emptyList(),
    val loading: Boolean = false,
    val loaded: Boolean = false,
    val unavailable: Boolean = false,
    val failed: Boolean = false
)

class CommitListViewModel(
    private val load: suspend () -> ApiResult
) : ViewModel() {
    private val mutableState = MutableStateFlow(CommitListState())
    val state: StateFlow<CommitListState> = mutableState

    fun refresh() {
        if (mutableState.value.loading) return
        mutableState.update { it.copy(loading = true, failed = false) }
        viewModelScope.launch {
            val result = load()
            val list = (result as? ApiResult.Success)?.let { parseCommitList(it.body) }
            // An older server does not know this address.
            val unknown = (result as? ApiResult.Refused)?.status == 404
            mutableState.update { current ->
                when {
                    list != null -> CommitListState(
                        commits = list.commits,
                        loaded = true,
                        unavailable = !list.available
                    )
                    unknown -> CommitListState(loaded = true, unavailable = true)
                    else -> current.copy(loading = false, failed = true)
                }
            }
        }
    }
}
