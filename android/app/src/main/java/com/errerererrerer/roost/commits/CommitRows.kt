package com.errerererrerer.roost.commits

import com.errerererrerer.roost.R

/** One item of the lazy list on the changes screen. */
sealed interface CommitRow {
    val key: String
    val last: Boolean

    data class File(val file: ChangedFile, val expanded: Boolean) : CommitRow {
        override val key = "file-${file.index}"
        override val last = !expanded
    }

    data class Line(
        val index: Int,
        val position: Int,
        val line: DiffLine,
        val digits: Int,
        override val last: Boolean
    ) : CommitRow {
        override val key = "line-$index-$position"
    }

    data class Note(val index: Int, val text: Int) : CommitRow {
        override val key = "note-$index"
        override val last = true
    }

    data class More(val index: Int, val loading: Boolean, val failed: Boolean) : CommitRow {
        override val key = "more-$index"
        override val last = true
    }
}

/** Returns the text shown instead of lines, or null when the file has lines to show. */
fun fileNote(file: ChangedFile, state: FileState): Int? = when {
    file.hidden -> R.string.commit_file_hidden
    file.binary -> R.string.commit_file_binary
    state.tooLarge -> R.string.commit_file_too_large
    file.additions + file.deletions > 0 -> null
    file.status == "renamed" -> R.string.commit_file_renamed
    else -> R.string.commit_file_no_lines
}

fun commitRows(files: List<ChangedFile>, states: Map<Int, FileState>): List<CommitRow> = buildList {
    files.forEach { file ->
        val state = states[file.index] ?: FileState()
        add(CommitRow.File(file, state.expanded))
        if (!state.expanded) return@forEach
        val note = fileNote(file, state)
        if (note != null) {
            add(CommitRow.Note(file.index, note))
            return@forEach
        }
        val more = state.nextOffset != null
        val digits = maxOf(3, state.lines.maxOfOrNull { it.number ?: 0 }.toString().length)
        state.lines.forEachIndexed { position, line ->
            val last = !more && position == state.lines.lastIndex
            add(CommitRow.Line(file.index, position, line, digits, last))
        }
        if (more) {
            add(CommitRow.More(file.index, state.loading, state.failed))
        }
    }
}
