package com.errerererrerer.roost.chat

import android.text.format.DateUtils
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.wrapContentWidth
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.errerererrerer.roost.R
import com.errerererrerer.roost.commits.CommitRef
import com.errerererrerer.roost.theme.SecondaryButton
import com.errerererrerer.roost.theme.replyTextStyle
import java.text.DecimalFormat
import java.text.DecimalFormatSymbols
import java.util.Locale

internal data class MessageStatPart(val format: Int, val value: String)

internal fun messageStatsParts(message: ChatMessage, locale: Locale): List<MessageStatPart> {
    if (message.author != Author.BOT || message.origin == Origin.SCRIPT) return emptyList()
    val stats = message.stats ?: return emptyList()
    return buildList {
        stats.outputTokens?.let {
            add(MessageStatPart(R.string.chat_stats_tokens, it.toString()))
        }
        stats.tokS?.let {
            add(MessageStatPart(R.string.chat_stats_tok_s, formatStatNumber(it, locale)))
        }
        stats.responseS?.let {
            add(MessageStatPart(R.string.chat_stats_response_s, formatStatNumber(it, locale)))
        }
    }
}

private fun formatStatNumber(value: Double, locale: Locale): String =
    DecimalFormat("0.#", DecimalFormatSymbols.getInstance(locale)).format(value)

@Composable
private fun messageStatsText(parts: List<MessageStatPart>): String {
    val text = StringBuilder()
    for (part in parts) {
        if (text.isNotEmpty()) text.append(", ")
        text.append(stringResource(part.format, part.value))
    }
    return text.toString()
}

@Composable
private fun MessageContent(
    message: ChatMessage,
    replyText: Boolean,
    modifier: Modifier = Modifier,
    onOpenCommit: (CommitRef) -> Unit = {}
) {
    val context = LocalContext.current
    Column(
        modifier = modifier,
        verticalArrangement = Arrangement.spacedBy(4.dp)
    ) {
        val originLabel = when (message.origin) {
            Origin.TELEGRAM -> stringResource(R.string.chat_origin_telegram)
            Origin.SCRIPT -> stringResource(R.string.chat_origin_script)
            Origin.APP -> null
        }
        if (originLabel != null) {
            Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(
                    text = originLabel,
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
                message.time?.let { time ->
                    Text(
                        text = DateUtils.formatDateTime(
                            context,
                            time * 1000L,
                            DateUtils.FORMAT_SHOW_DATE or
                                DateUtils.FORMAT_SHOW_TIME
                        ),
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
            }
        }
        if (message.text.isNotEmpty()) {
            SelectionContainer {
                if (replyText) {
                    Text(
                        text = message.text,
                        modifier = Modifier.fillMaxWidth(),
                        style = replyTextStyle
                    )
                } else {
                    Text(text = message.text)
                }
            }
        }
        val statsParts = messageStatsParts(
            message,
            LocalConfiguration.current.locales[0]
        )
        if (statsParts.isNotEmpty()) {
            Text(
                text = messageStatsText(statsParts),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
        }
        MessageFileNames(message.files)
        message.commit?.let { commit ->
            SecondaryButton(
                text = stringResource(R.string.commit_open),
                onClick = { onOpenCommit(commit) }
            )
        }
        if (message.author == Author.USER && message.origin == Origin.APP) {
            Text(
                text = stringResource(R.string.chat_delivered),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
        }
    }
}

@Composable
internal fun MessageBubble(message: ChatMessage, onOpenCommit: (CommitRef) -> Unit = {}) {
    if (message.author == Author.USER) {
        BoxWithConstraints(modifier = Modifier.fillMaxWidth()) {
            Surface(
                modifier = Modifier
                    .align(Alignment.CenterEnd)
                    .wrapContentWidth()
                    .widthIn(max = maxWidth * 0.8f),
                color = MaterialTheme.colorScheme.surfaceVariant,
                shape = RoundedCornerShape(20.dp)
            ) {
                MessageContent(
                    message = message,
                    replyText = false,
                    modifier = Modifier.padding(12.dp)
                )
            }
        }
    } else {
        MessageContent(
            message = message,
            replyText = true,
            modifier = Modifier.fillMaxWidth(),
            onOpenCommit = onOpenCommit
        )
    }
}

@Composable
internal fun QueuedBubble(
    queuedMessage: QueuedMessage,
    onRemove: () -> Unit
) {
    BoxWithConstraints(modifier = Modifier.fillMaxWidth()) {
        Surface(
            modifier = Modifier
                .align(Alignment.CenterEnd)
                .wrapContentWidth()
                .widthIn(max = maxWidth * 0.8f),
            color = MaterialTheme.colorScheme.surfaceVariant,
            shape = RoundedCornerShape(20.dp)
        ) {
            Column(
                modifier = Modifier.padding(12.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                if (queuedMessage.text.isNotEmpty()) {
                    SelectionContainer {
                        Text(text = queuedMessage.text)
                    }
                }
                MessageFileNames(queuedMessage.files)
                Text(
                    text = stringResource(R.string.chat_queued_waiting),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
                TextButton(
                    onClick = onRemove,
                    modifier = Modifier
                        .align(Alignment.End)
                        .defaultMinSize(minWidth = 48.dp, minHeight = 48.dp)
                ) {
                    Text(
                        text = stringResource(R.string.chat_remove_queued),
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
            }
        }
    }
}

private fun chatErrorText(error: ChatError, detail: String?): Int = when (error) {
    ChatError.EMPTY -> R.string.chat_error_empty
    ChatError.TOO_LONG -> R.string.chat_error_too_long
    ChatError.QUEUE_FULL -> R.string.chat_error_queue_full
    ChatError.TOO_MANY_FILES -> R.string.chat_error_too_many_files
    ChatError.FILE_TOO_LARGE -> R.string.chat_error_file_too_large
    ChatError.FILE_EMPTY -> R.string.chat_error_file_empty
    ChatError.FILE_FAILED -> R.string.chat_error_file_failed
    ChatError.GROUP_RUNNING -> R.string.chat_error_group_running
    ChatError.BOT_BUSY -> R.string.chat_error_bot_busy
    ChatError.STATE_UNKNOWN -> R.string.chat_error_state_unknown
    ChatError.UNPAIRED -> R.string.chat_error_unpaired
    ChatError.BOT_FAILED -> when (detail) {
        "bot timed out" -> R.string.chat_error_bot_timed_out
        "bot unreachable" -> R.string.chat_error_bot_unreachable
        else -> R.string.chat_error_bot_failed
    }
    ChatError.FORGOTTEN -> R.string.chat_error_forgotten
    ChatError.OLDER_FAILED -> R.string.chat_error_older_failed
    ChatError.SERVER -> R.string.chat_error_server
}

internal fun messageKeys(messages: List<ChatMessage>): List<String> {
    val used = mutableSetOf<String>()
    return messages.mapIndexed { index, message ->
        val key = when {
            message.jobId != null -> "job-${message.author}-${message.jobId}"
            message.id != null -> "id-${message.id}"
            else -> "index-$index"
        }
        // A repeated key would stop the app.
        if (used.add(key)) key else "repeated-$index".also { used.add(it) }
    }
}

internal fun summaryMarkerIndex(messages: List<ChatMessage>, summarizedBefore: Long?): Int? {
    if (summarizedBefore == null) return null
    val index = messages.indexOfFirst { message -> message.id != null && message.id >= summarizedBefore }
    return index.takeIf { it > 0 }
}

@Composable
private fun SummaryMarker() {
    Column(
        modifier = Modifier.fillMaxWidth().padding(vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp)
    ) {
        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
        Text(
            text = stringResource(R.string.chat_summary_marker),
            modifier = Modifier.fillMaxWidth(),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            textAlign = TextAlign.Center
        )
    }
}

@Composable
private fun OlderMessages(loading: Boolean, onLoad: () -> Unit) {
    TextButton(
        onClick = onLoad,
        enabled = !loading,
        modifier = Modifier.fillMaxWidth().defaultMinSize(minHeight = 48.dp)
    ) {
        Text(
            text = stringResource(
                if (loading) R.string.chat_loading_older else R.string.chat_load_older
            )
        )
    }
}

internal data class OlderState(val available: Boolean, val loading: Boolean)

@Composable
internal fun ChatMessageList(
    messages: List<ChatMessage>,
    older: OlderState,
    summarizedBefore: Long?,
    onLoadOlder: () -> Unit,
    queued: List<QueuedMessage>,
    showProgress: Boolean,
    offline: Boolean,
    errorState: ChatError?,
    detail: String?,
    listState: LazyListState,
    onRemoveQueued: (Int) -> Unit,
    onOpenCommit: (CommitRef) -> Unit,
    modifier: Modifier
) {
    val keys = remember(messages) { messageKeys(messages) }
    val markerIndex = remember(messages, summarizedBefore) {
        summaryMarkerIndex(messages, summarizedBefore)
    }
    LazyColumn(
        state = listState,
        modifier = modifier.fillMaxWidth().padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        if (older.available) {
            item(key = "older") {
                OlderMessages(loading = older.loading, onLoad = onLoadOlder)
            }
        }
        itemsIndexed(messages, key = { index, _ -> keys[index] }) { index, message ->
            Column {
                if (index == markerIndex) SummaryMarker()
                MessageBubble(message = message, onOpenCommit = onOpenCommit)
            }
        }
        if (showProgress) {
            item {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    CircularProgressIndicator(modifier = Modifier.size(20.dp))
                    Text(
                        text = stringResource(R.string.chat_waiting),
                        modifier = Modifier.padding(start = 8.dp)
                    )
                }
            }
        }
        itemsIndexed(queued) { index, queuedMessage ->
            QueuedBubble(
                queuedMessage = queuedMessage,
                onRemove = { onRemoveQueued(index) }
            )
        }
        if (offline) {
            item {
                Text(
                    text = stringResource(R.string.chat_offline_waiting),
                    color = MaterialTheme.colorScheme.error
                )
            }
        }
        val error = errorState
        if (error != null) {
            item {
                Text(
                    text = stringResource(chatErrorText(error, detail)),
                    color = MaterialTheme.colorScheme.error
                )
            }
        }
    }
}
