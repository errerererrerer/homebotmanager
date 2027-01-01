package com.errerererrerer.roost.commits

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.errerererrerer.roost.http.ApiResult
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

enum class CommitError {
    NOT_FOUND,
    FAILED
}

data class FileState(
    val expanded: Boolean = false,
    val lines: List<DiffLine> = emptyList(),
    val nextOffset: Int? = 0,
    val loading: Boolean = false,
    val failed: Boolean = false,
    val tooLarge: Boolean = false
) {
    val loaded: Boolean
        get() = nextOffset != 0
}

data class CommitState(
    val ref: CommitRef? = null,
    val details: CommitDetails? = null,
    val loading: Boolean = false,
    val error: CommitError? = null,
    val files: Map<Int, FileState> = emptyMap()
)

class CommitViewModel(
    private val load: suspend (String) -> ApiResult
) : ViewModel() {
    private val mutableState = MutableStateFlow(CommitState())
    val state: StateFlow<CommitState> = mutableState
    private var detailsJob: Job? = null
    private val fileJobs = mutableMapOf<Int, Job>()

    fun open(ref: CommitRef) {
        val current = mutableState.value
        if (current.ref == ref && (current.loading || current.details != null)) return
        detailsJob?.cancel()
        fileJobs.values.forEach { it.cancel() }
        fileJobs.clear()
        mutableState.value = CommitState(ref = ref, loading = true)
        detailsJob = viewModelScope.launch {
            val result = load("/v1/commits/${ref.path}")
            val details = (result as? ApiResult.Success)?.let { parseCommitDetails(it.body) }
            mutableState.update {
                it.copy(
                    details = details,
                    loading = false,
                    error = if (details == null) errorOf(result) else null
                )
            }
        }
    }

    fun retry() {
        mutableState.value.ref?.let(::open)
    }

    fun toggle(file: ChangedFile) {
        val current = fileState(file.index)
        if (current.expanded) {
            fileJobs.remove(file.index)?.cancel()
            updateFile(file.index) { it.copy(expanded = false, loading = false) }
            return
        }
        updateFile(file.index) { it.copy(expanded = true) }
        if (!current.loaded && fileNote(file, current) == null) {
            loadLines(file.index)
        }
    }

    /** Loads the first or the next lines of an expanded file, also after a failure. */
    fun loadLines(index: Int) {
        val ref = mutableState.value.ref ?: return
        val current = fileState(index)
        val offset = current.nextOffset ?: return
        if (current.loading || !current.expanded) return
        updateFile(index) { it.copy(loading = true, failed = false) }
        fileJobs[index] = viewModelScope.launch {
            val result = load("/v1/commits/${ref.path}/files/$index?offset=$offset")
            val page = (result as? ApiResult.Success)?.let { parseDiffPage(it.body) }
            if (page == null && errorOf(result) == CommitError.NOT_FOUND) {
                mutableState.update { it.copy(error = CommitError.NOT_FOUND) }
            }
            updateFile(index) {
                if (page == null) {
                    it.copy(loading = false, failed = true)
                } else {
                    it.copy(
                        lines = it.lines + page.lines,
                        nextOffset = page.nextOffset?.takeIf { next -> next > offset },
                        loading = false,
                        tooLarge = page.tooLarge
                    )
                }
            }
        }
    }

    private fun fileState(index: Int): FileState = mutableState.value.files[index] ?: FileState()

    private fun updateFile(index: Int, change: (FileState) -> FileState) {
        mutableState.update {
            it.copy(files = it.files + (index to change(it.files[index] ?: FileState())))
        }
    }

    private fun errorOf(result: ApiResult): CommitError =
        if ((result as? ApiResult.Refused)?.status == 404) CommitError.NOT_FOUND else CommitError.FAILED
}
