package com.errerererrerer.roost.commits

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.colorResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.errerererrerer.roost.AppContainer
import com.errerererrerer.roost.R
import com.errerererrerer.roost.pairing.Pairing
import com.errerererrerer.roost.theme.SecondaryButton

private val codeStyle = TextStyle(
    fontFamily = FontFamily.Monospace,
    fontSize = 12.sp,
    lineHeight = 18.sp
)

@Composable
fun CommitScreen(
    pairing: Pairing,
    container: AppContainer,
    commit: CommitRef,
    onOpenList: () -> Unit,
    onBack: () -> Unit,
    modifier: Modifier = Modifier
) {
    val commitViewModel: CommitViewModel = viewModel(key = "commit_${pairing.deviceId}") {
        CommitViewModel { path -> container.signedClient(pairing).get(path) }
    }
    val state by commitViewModel.state.collectAsStateWithLifecycle()
    LaunchedEffect(commitViewModel, commit) { commitViewModel.open(commit) }
    BackHandler(onBack = onBack)

    Column(modifier = modifier.fillMaxSize()) {
        CommitTopBar(title = stringResource(R.string.commit_title), onBack = onBack)
        // The view model outlives this screen, so it can still hold the previous commit.
        CommitContent(
            state = if (state.ref == commit) state else CommitState(ref = commit, loading = true),
            onRetry = commitViewModel::retry,
            onOpenList = onOpenList,
            onToggle = commitViewModel::toggle,
            onMore = commitViewModel::loadLines,
            modifier = Modifier.weight(1f)
        )
    }
}

@Composable
internal fun CommitContent(
    state: CommitState,
    onRetry: () -> Unit,
    onOpenList: () -> Unit,
    onToggle: (ChangedFile) -> Unit,
    onMore: (Int) -> Unit,
    modifier: Modifier = Modifier
) {
    val details = state.details
    val rows = remember(details, state.files) { commitRows(details?.files.orEmpty(), state.files) }
    LazyColumn(
        modifier = modifier.fillMaxWidth(),
        contentPadding = PaddingValues(start = 12.dp, end = 12.dp, bottom = 24.dp)
    ) {
        if (state.loading) {
            item { CircularProgressIndicator(modifier = Modifier.padding(8.dp)) }
        }
        if (details != null) {
            item(key = "header") { CommitHeader(details) }
        }
        when (state.error) {
            CommitError.NOT_FOUND -> item(key = "error") { CommitNotFound(onOpenList) }
            CommitError.FAILED -> item(key = "error") { LoadingFailed(onRetry) }
            null -> Unit
        }
        items(rows, key = { it.key }, contentType = { it::class }) { row ->
            when (row) {
                is CommitRow.File -> FileRow(row) { onToggle(row.file) }
                is CommitRow.Line -> LineRow(row)
                is CommitRow.Note -> FileNote(stringResource(row.text))
                is CommitRow.More -> MoreRow(row) { onMore(row.index) }
            }
        }
        if (details != null && details.moreFiles > 0) {
            item(key = "more-files") {
                Text(
                    text = stringResource(R.string.commit_more_files, details.moreFiles),
                    modifier = Modifier.padding(horizontal = 4.dp, vertical = 12.dp),
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
        }
    }
}

@Composable
private fun CommitHeader(details: CommitDetails) {
    Column(
        modifier = Modifier.fillMaxWidth().padding(horizontal = 4.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp)
    ) {
        SelectionContainer {
            Text(text = details.subject, style = MaterialTheme.typography.titleLarge)
        }
        CommitCaption(
            listOfNotNull(
                details.repo,
                details.time?.let { commitTime(it) },
                stringResource(R.string.commit_id, details.sha.take(7))
            )
        )
        if (details.body.isNotBlank()) {
            SelectionContainer {
                Text(text = details.body, style = MaterialTheme.typography.bodyMedium)
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(text = stringResource(R.string.commit_files, details.files.size + details.moreFiles))
            LineCounts(details.additions, details.deletions)
        }
    }
}

@Composable
private fun LineCounts(additions: Int, deletions: Int) {
    val added = stringResource(R.string.commit_added_lines, additions)
    val removed = stringResource(R.string.commit_removed_lines, deletions)
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(
            text = "+$additions",
            modifier = Modifier.clearAndSetSemantics { contentDescription = added },
            color = MaterialTheme.colorScheme.tertiary,
            style = MaterialTheme.typography.labelLarge
        )
        Text(
            text = "\u2212$deletions",
            modifier = Modifier.clearAndSetSemantics { contentDescription = removed },
            color = MaterialTheme.colorScheme.error,
            style = MaterialTheme.typography.labelLarge
        )
    }
}

@Composable
private fun CommitNotFound(onOpenList: () -> Unit) {
    Column(
        modifier = Modifier.padding(4.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        Text(text = stringResource(R.string.commit_not_found))
        SecondaryButton(text = stringResource(R.string.commits_title), onClick = onOpenList)
    }
}

/** Joins neighbouring items of the list into one card. */
@Composable
private fun Modifier.cardPart(first: Boolean, last: Boolean, color: Color = Color.Unspecified): Modifier {
    val top = if (first) 16.dp else 0.dp
    val bottom = if (last) 16.dp else 0.dp
    val shape = RoundedCornerShape(topStart = top, topEnd = top, bottomStart = bottom, bottomEnd = bottom)
    val background = if (color == Color.Unspecified) MaterialTheme.colorScheme.surfaceContainer else color
    return fillMaxWidth().clip(shape).background(background)
}

@Composable
private fun FileRow(row: CommitRow.File, onToggle: () -> Unit) {
    val file = row.file
    val expansion = stringResource(
        if (row.expanded) R.string.commit_file_expanded else R.string.commit_file_collapsed
    )
    Row(
        modifier = Modifier
            .padding(top = 10.dp)
            .cardPart(first = true, last = row.last)
            .clickable(onClick = onToggle)
            .semantics { stateDescription = expansion }
            .padding(14.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Text(
            text = if (row.expanded) "\u25BE" else "\u25B8",
            modifier = Modifier.clearAndSetSemantics {},
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
        Column(modifier = Modifier.weight(1f)) {
            Text(text = file.name, style = MaterialTheme.typography.titleSmall)
            FileCaption(file.folder)
            if (file.oldPath != null) {
                FileCaption(stringResource(R.string.commit_file_old_path, file.oldPath))
            }
            when (file.status) {
                "added" -> FileCaption(stringResource(R.string.commit_file_added))
                "deleted" -> FileCaption(stringResource(R.string.commit_file_deleted))
            }
        }
        if (!file.binary) {
            LineCounts(file.additions, file.deletions)
        }
    }
}

@Composable
private fun FileCaption(text: String) {
    if (text.isNotEmpty()) {
        Text(
            text = text,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.bodySmall,
            maxLines = 1,
            overflow = TextOverflow.MiddleEllipsis
        )
    }
}

@Composable
private fun LineRow(row: CommitRow.Line) {
    val line = row.line
    if (line.kind == "hunk") {
        Text(
            text = line.text,
            modifier = Modifier
                .cardPart(first = false, last = row.last, color = MaterialTheme.colorScheme.surfaceVariant)
                .padding(horizontal = 12.dp, vertical = 4.dp),
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            style = codeStyle,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
        return
    }
    val background: Color
    val accent: Color
    val mark: String
    val description: String
    when (line.kind) {
        "added" -> {
            background = colorResource(R.color.roost_diff_added)
            accent = MaterialTheme.colorScheme.tertiary
            mark = "+"
            description = stringResource(R.string.commit_line_added)
        }
        "removed" -> {
            background = colorResource(R.color.roost_diff_removed)
            accent = MaterialTheme.colorScheme.error
            mark = "\u2212"
            description = stringResource(R.string.commit_line_removed)
        }
        else -> {
            background = MaterialTheme.colorScheme.surfaceContainer
            accent = MaterialTheme.colorScheme.onSurfaceVariant
            mark = " "
            description = ""
        }
    }
    val number = (line.number?.toString() ?: "").padStart(row.digits)
    Row(
        modifier = Modifier
            .cardPart(first = false, last = row.last, color = background)
            .padding(horizontal = 10.dp)
            .semantics(mergeDescendants = true) {},
        horizontalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        Text(
            text = "$number $mark",
            modifier = Modifier.clearAndSetSemantics { contentDescription = "$number $description".trim() },
            color = accent,
            style = codeStyle,
            softWrap = false
        )
        SelectionContainer(modifier = Modifier.weight(1f)) {
            Text(text = line.text.replace("\t", "    "), style = codeStyle)
        }
    }
}

@Composable
private fun FileNote(text: String) {
    Text(
        text = text,
        modifier = Modifier.cardPart(first = false, last = true).padding(14.dp),
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        style = MaterialTheme.typography.bodyMedium
    )
}

@Composable
private fun MoreRow(row: CommitRow.More, onMore: () -> Unit) {
    Column(modifier = Modifier.cardPart(first = false, last = true).padding(14.dp)) {
        when {
            row.loading -> CircularProgressIndicator()
            row.failed -> LoadingFailed(onMore)
            else -> SecondaryButton(text = stringResource(R.string.commit_show_more), onClick = onMore)
        }
    }
}
