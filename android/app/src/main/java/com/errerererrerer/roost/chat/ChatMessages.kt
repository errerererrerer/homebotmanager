package com.errerererrerer.roost.chat

import android.text.format.DateUtils
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import com.errerererrerer.roost.R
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
internal fun MessageBubble(message: ChatMessage) {
    val context = LocalContext.current
    val isUser = message.author == Author.USER
    val originLabel = when (message.origin) {
        Origin.TELEGRAM -> stringResource(R.string.chat_origin_telegram)
        Origin.SCRIPT -> stringResource(R.string.chat_origin_script)
        Origin.APP -> null
    }
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = if (isUser) Arrangement.End else Arrangement.Start
    ) {
        Surface(
            color = if (isUser) {
                MaterialTheme.colorScheme.primaryContainer
            } else {
                MaterialTheme.colorScheme.surfaceVariant
            },
            shape = MaterialTheme.shapes.medium,
            modifier = Modifier.fillMaxWidth(0.85f)
        ) {
            Column(
                modifier = Modifier.padding(12.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                if (originLabel != null) {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text(
                            text = originLabel,
                            style = MaterialTheme.typography.labelSmall
                        )
                        message.time?.let { time ->
                            Text(
                                text = DateUtils.formatDateTime(
                                    context,
                                    time * 1000L,
                                    DateUtils.FORMAT_SHOW_DATE or
                                        DateUtils.FORMAT_SHOW_TIME
                                ),
                                style = MaterialTheme.typography.labelSmall
                            )
                        }
                    }
                }
                if (message.text.isNotEmpty()) {
                    SelectionContainer {
                        Text(text = message.text)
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
                if (isUser && message.origin == Origin.APP) {
                    Text(
                        text = stringResource(R.string.chat_delivered),
                        style = MaterialTheme.typography.bodySmall
                    )
                }
            }
        }
    }
}

@Composable
internal fun QueuedBubble(
    queuedMessage: QueuedMessage,
    onRemove: () -> Unit
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.End
    ) {
        Surface(
            color = MaterialTheme.colorScheme.primaryContainer,
            shape = MaterialTheme.shapes.medium,
            modifier = Modifier.fillMaxWidth(0.85f)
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
                    style = MaterialTheme.typography.bodySmall
                )
                TextButton(
                    onClick = onRemove,
                    modifier = Modifier.align(Alignment.End)
                ) {
                    Text(text = stringResource(R.string.chat_remove_queued))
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
    ChatError.SERVER -> R.string.chat_error_server
}

@Composable
internal fun ChatMessageList(
    messages: List<ChatMessage>,
    queued: List<QueuedMessage>,
    showProgress: Boolean,
    offline: Boolean,
    errorState: ChatError?,
    detail: String?,
    listState: LazyListState,
    onRemoveQueued: (Int) -> Unit,
    modifier: Modifier
) {
    LazyColumn(
        state = listState,
        modifier = modifier.fillMaxWidth().padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        items(messages) { message ->
            MessageBubble(message = message)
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
