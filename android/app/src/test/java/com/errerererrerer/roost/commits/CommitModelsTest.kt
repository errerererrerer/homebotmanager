package com.errerererrerer.roost.commits

import com.errerererrerer.roost.R
import com.errerererrerer.roost.chat.Author
import com.errerererrerer.roost.chat.ChatMessage
import com.errerererrerer.roost.chat.Conversation
import com.errerererrerer.roost.chat.decodeConversation
import com.errerererrerer.roost.chat.encodeConversation
import com.errerererrerer.roost.chat.parseRemotePage
import org.junit.Assert.assertEquals
import org.junit.Test

class CommitModelsTest {
    private val sha = "4a3c80b".padEnd(64, '0')

    @Test
    fun commitRefAcceptsOnlySafeNames() {
        assertEquals(CommitRef("my.repo", "4a3c80b"), commitRef("my.repo/4a3c80b"))
        listOf(null, "", "repo", "repo/4a3c8", "repo/4A3C80B", "../4a3c80b", "a/b/4a3c80b", "a?b/4a3c80b").forEach {
            assertEquals(null, commitRef(it))
        }
    }

    @Test
    fun parsesCommitListAndSkipsUnsafeEntries() {
        val body = """{"available":true,"commits":[
            {"repo":"demo","sha":"$sha","subject":"First","time":5},
            {"repo":"..","sha":"$sha"},
            {"repo":"demo","sha":"$sha","subject":"Repeated"}]}"""
        assertEquals(CommitList(listOf(CommitSummary("demo", sha, "First", 5L))), parseCommitList(body))
        assertEquals(CommitList(emptyList(), false), parseCommitList("""{"commits":[],"available":false}"""))
        assertEquals(null, parseCommitList("""{"available":true}"""))
        assertEquals(null, parseCommitList("not JSON"))
    }

    @Test
    fun parsesDetailsWithMissingOptionalFields() {
        val body = """{"repo":"demo","sha":"$sha","files":[{"index":0,"path":"a/b/c.kt"},{"index":1,"path":"d"}]}"""
        val details = requireNotNull(parseCommitDetails(body))
        assertEquals(listOf("c.kt" to "a/b", "d" to ""), details.files.map { it.name to it.folder })
        assertEquals(0, details.moreFiles)
        assertEquals(null, parseCommitDetails("""{"repo":"demo","sha":"$sha"}"""))
    }

    @Test
    fun parsesLinesAndChoosesTheirNumbers() {
        val body = """{"lines":[{"kind":"hunk","old":null,"new":null,"text":"@@"},
            {"kind":"removed","old":4,"new":null,"text":"a"},{"kind":"added","old":null,"new":5,"text":"b"},
            {"kind":"context","old":6,"new":7,"text":"c"}],"next_offset":500,"too_large":false}"""
        val page = requireNotNull(parseDiffPage(body))
        assertEquals(listOf(null, 4, 5, 7), page.lines.map { it.number })
        assertEquals(500, page.nextOffset)
        assertEquals(null, parseDiffPage("""{"lines":3}"""))
    }

    @Test
    fun rowsFollowTheStateOfEachFile() {
        val files = listOf(
            ChangedFile(0, "closed", additions = 1),
            ChangedFile(1, "open", additions = 2),
            ChangedFile(2, "done", additions = 1),
            ChangedFile(3, "hidden", additions = 1, hidden = true)
        )
        val line = DiffLine("added", null, 1234, "x")
        val states = mapOf(
            1 to FileState(expanded = true, lines = listOf(line), nextOffset = 500, loading = true),
            2 to FileState(expanded = true, lines = listOf(line, line), nextOffset = null),
            3 to FileState(expanded = true)
        )
        val expected = listOf(
            CommitRow.File(files[0], false),
            CommitRow.File(files[1], true),
            CommitRow.Line(1, 0, line, 4, last = false),
            CommitRow.More(1, loading = true, failed = false),
            CommitRow.File(files[2], true),
            CommitRow.Line(2, 0, line, 4, last = false),
            CommitRow.Line(2, 1, line, 4, last = true),
            CommitRow.File(files[3], true),
            CommitRow.Note(3, R.string.commit_file_hidden)
        )
        val rows = commitRows(files, states)
        assertEquals(expected, rows)
        assertEquals(rows.size, rows.map { it.key }.toSet().size)
        assertEquals(listOf(true, false), listOf(rows[0].last, rows[1].last))
    }

    @Test
    fun notesExplainFilesWithoutLines() {
        val file = ChangedFile(0, "a")
        assertEquals(R.string.commit_file_no_lines, fileNote(file, FileState()))
        assertEquals(R.string.commit_file_renamed, fileNote(file.copy(status = "renamed"), FileState()))
        assertEquals(R.string.commit_file_binary, fileNote(file.copy(binary = true), FileState()))
        assertEquals(R.string.commit_file_too_large, fileNote(file.copy(additions = 1), FileState(tooLarge = true)))
        assertEquals(null, fileNote(file.copy(status = "renamed", deletions = 1), FileState()))
    }

    @Test
    fun onlyScriptMessagesKeepASafeCommit() {
        fun message(author: String, repo: String) =
            """{"author":"$author","text":"t","commit":{"repo":"$repo","sha":"4a3c80b"}}"""
        val messages = listOf(
            message("script", "demo"),
            message("bot", "demo"),
            message("script", "a/b"),
            """{"author":"script","text":"t"}"""
        )
        val page = requireNotNull(
            parseRemotePage("""{"messages":[${messages.joinToString(",")}],"last_id":4,"more":false}""")
        )
        assertEquals(listOf(CommitRef("demo", "4a3c80b"), null, null, null), page.messages.map { it.commit })
    }

    @Test
    fun savedConversationsKeepCommitsAndOldOnesStillOpen() {
        val conversation = Conversation(listOf(ChatMessage(Author.BOT, "t", commit = CommitRef("demo", "4a3c80b"))))
        assertEquals(conversation, decodeConversation(encodeConversation(conversation)))
        val old = decodeConversation("""{"messages":[{"author":"BOT","text":"t"}]}""")
        assertEquals(listOf(ChatMessage(Author.BOT, "t")), old?.messages)
    }
}
