package com.errerererrerer.roost.commits

import kotlinx.serialization.DeserializationStrategy
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

private val repoPattern = Regex("[A-Za-z0-9._-]{1,64}")
private val shaPattern = Regex("[0-9a-f]{7,64}")

@Serializable
data class CommitRef(val repo: String, val sha: String) {
    /** Only such names may be put into a request path. */
    val isValid: Boolean
        get() = repoPattern.matches(repo) && repo.any { it != '.' } && shaPattern.matches(sha)

    val path: String
        get() = "$repo/$sha"
}

fun commitRef(path: String?): CommitRef? {
    val parts = path?.split('/') ?: return null
    return parts.takeIf { it.size == 2 }
        ?.let { (repo, sha) -> CommitRef(repo, sha) }
        ?.takeIf { it.isValid }
}

@Serializable
data class CommitSummary(
    val repo: String,
    val sha: String,
    val subject: String = "",
    val time: Long? = null
) {
    val ref: CommitRef
        get() = CommitRef(repo, sha)
}

@Serializable
data class CommitList(
    val commits: List<CommitSummary>,
    val available: Boolean = true
)

@Serializable
data class ChangedFile(
    val index: Int,
    val path: String,
    @SerialName("old_path") val oldPath: String? = null,
    val status: String = "modified",
    val additions: Int = 0,
    val deletions: Int = 0,
    val binary: Boolean = false,
    val hidden: Boolean = false
) {
    val name: String
        get() = path.substringAfterLast('/')

    val folder: String
        get() = path.substringBeforeLast('/', "")
}

@Serializable
data class CommitDetails(
    val repo: String,
    val sha: String,
    val subject: String = "",
    val time: Long? = null,
    val body: String = "",
    val additions: Int = 0,
    val deletions: Int = 0,
    val files: List<ChangedFile>,
    @SerialName("more_files") val moreFiles: Int = 0
)

@Serializable
data class DiffLine(
    val kind: String,
    val old: Int? = null,
    val new: Int? = null,
    val text: String = ""
) {
    /** A removed line has only its old number, every other line shows the new one. */
    val number: Int?
        get() = if (kind == "removed") old else new
}

@Serializable
data class DiffPage(
    val lines: List<DiffLine>,
    @SerialName("next_offset") val nextOffset: Int? = null,
    @SerialName("too_large") val tooLarge: Boolean = false
)

private val commitJson = Json { ignoreUnknownKeys = true }

private fun <T> parse(serializer: DeserializationStrategy<T>, body: String): T? = try {
    commitJson.decodeFromString(serializer, body)
} catch (_: IllegalArgumentException) {
    null
}

fun parseCommitList(body: String): CommitList? = parse(CommitList.serializer(), body)?.let { list ->
    list.copy(commits = list.commits.filter { it.ref.isValid }.distinctBy { it.ref })
}

fun parseCommitDetails(body: String): CommitDetails? = parse(CommitDetails.serializer(), body)?.let { details ->
    details.copy(files = details.files.distinctBy { it.index })
}

fun parseDiffPage(body: String): DiffPage? = parse(DiffPage.serializer(), body)
