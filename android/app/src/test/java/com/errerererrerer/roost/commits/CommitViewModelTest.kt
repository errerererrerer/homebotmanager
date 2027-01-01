package com.errerererrerer.roost.commits

import com.errerererrerer.roost.http.ApiResult
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class CommitViewModelTest {
    private val first = CommitRef("demo", "aaaaaaa")
    private val second = CommitRef("demo", "bbbbbbb")
    private val file = ChangedFile(0, "a.txt", additions = 3)
    private val requests = mutableListOf<String>()

    private fun TestScope.useTestMain() {
        Dispatchers.setMain(StandardTestDispatcher(testScheduler))
    }

    @After
    fun resetMainDispatcher() {
        Dispatchers.resetMain()
    }

    private fun details(ref: CommitRef): ApiResult = ApiResult.Success(
        """{"repo":"${ref.repo}","sha":"${ref.sha}","subject":"${ref.sha}","files":[
            {"index":0,"path":"a.txt","additions":3},{"index":1,"path":".env","additions":1,"hidden":true}]}"""
    )

    private fun page(text: String, next: Int?): ApiResult = ApiResult.Success(
        """{"lines":[{"kind":"added","new":1,"text":"$text"}],"next_offset":$next,"too_large":false}"""
    )

    private fun viewModel(answer: suspend (String) -> ApiResult) = CommitViewModel { path ->
        requests += path
        answer(path)
    }

    private fun CommitViewModel.texts(index: Int = 0): List<String> =
        state.value.files[index]?.lines.orEmpty().map { it.text }

    @Test
    fun linesAreLoadedOnlyForAnExpandedFileAndPageByPage() = runTest {
        useTestMain()
        val viewModel = viewModel { path ->
            when {
                path.endsWith("offset=0") -> page("one", 500)
                path.endsWith("offset=500") -> page("two", null)
                else -> details(first)
            }
        }
        viewModel.open(first)
        advanceUntilIdle()
        assertEquals(listOf("/v1/commits/demo/aaaaaaa"), requests)

        viewModel.toggle(file)
        advanceUntilIdle()
        viewModel.loadLines(0)
        viewModel.loadLines(0)
        advanceUntilIdle()
        viewModel.loadLines(0)
        advanceUntilIdle()
        assertEquals(listOf("one", "two"), viewModel.texts())
        assertEquals(3, requests.size)

        viewModel.toggle(file)
        viewModel.toggle(file)
        viewModel.open(first)
        advanceUntilIdle()
        assertEquals(3, requests.size)
        assertEquals(true, viewModel.state.value.files[0]?.expanded)
    }

    @Test
    fun hiddenFileIsExpandedWithoutARequest() = runTest {
        useTestMain()
        val viewModel = viewModel { details(first) }
        viewModel.open(first)
        advanceUntilIdle()
        viewModel.toggle(ChangedFile(1, ".env", additions = 1, hidden = true))
        advanceUntilIdle()
        assertEquals(1, requests.size)
        assertEquals(true, viewModel.state.value.files[1]?.expanded)
    }

    @Test
    fun lateAnswersOfAnotherCommitAndACollapsedFileAreIgnored() = runTest {
        useTestMain()
        val lateDetails = CompletableDeferred<ApiResult>()
        val lateLines = CompletableDeferred<ApiResult>()
        val viewModel = viewModel { path ->
            when {
                path.contains("/files/") -> lateLines.await()
                path.endsWith("aaaaaaa") -> lateDetails.await()
                else -> details(second)
            }
        }
        viewModel.open(first)
        runCurrent()
        viewModel.open(second)
        lateDetails.complete(details(first))
        advanceUntilIdle()
        assertEquals("bbbbbbb", viewModel.state.value.details?.sha)

        viewModel.toggle(file)
        runCurrent()
        viewModel.toggle(file)
        lateLines.complete(page("late", null))
        advanceUntilIdle()
        assertEquals(FileState(), viewModel.state.value.files[0])
    }

    @Test
    fun failuresKeepWhatIsVisibleAndCanBeRetried() = runTest {
        useTestMain()
        val answers = ArrayDeque(
            listOf(
                ApiResult.Offline,
                details(first),
                page("one", 500),
                ApiResult.Refused(503, "git error"),
                page("two", null)
            )
        )
        val viewModel = viewModel { answers.removeFirst() }
        viewModel.open(first)
        advanceUntilIdle()
        assertEquals(CommitError.FAILED, viewModel.state.value.error)
        viewModel.retry()
        advanceUntilIdle()
        assertEquals(null, viewModel.state.value.error)

        viewModel.toggle(file)
        advanceUntilIdle()
        viewModel.loadLines(0)
        advanceUntilIdle()
        assertEquals(listOf("one"), viewModel.texts())
        assertEquals(true, viewModel.state.value.files[0]?.failed)
        viewModel.loadLines(0)
        advanceUntilIdle()
        assertEquals(listOf("one", "two"), viewModel.texts())
        assertEquals(requests[3], requests[4])
    }

    @Test
    fun missingCommitIsReported() = runTest {
        useTestMain()
        val viewModel = viewModel { ApiResult.Refused(404, "not found") }
        viewModel.open(first)
        advanceUntilIdle()
        assertEquals(CommitState(ref = first, error = CommitError.NOT_FOUND), viewModel.state.value)
    }

    @Test
    fun listIsRefreshedAndKeepsCommitsAfterAFailure() = runTest {
        useTestMain()
        val body = """{"commits":[{"repo":"demo","sha":"aaaaaaa","subject":"s"}],"available":true}"""
        val answers = ArrayDeque(
            listOf(ApiResult.Success(body), ApiResult.Offline, ApiResult.Refused(404, "Not Found"))
        )
        val viewModel = CommitListViewModel { answers.removeFirst() }
        val commits = listOf(CommitSummary("demo", "aaaaaaa", "s"))
        val expected = listOf(
            CommitListState(commits, loaded = true),
            CommitListState(commits, loaded = true, failed = true),
            CommitListState(loaded = true, unavailable = true)
        )
        expected.forEach { state ->
            viewModel.refresh()
            advanceUntilIdle()
            assertEquals(state, viewModel.state.value)
        }
    }
}
