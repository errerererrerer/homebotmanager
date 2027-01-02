package com.errerererrerer.roost.chat

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.errerererrerer.roost.AppContainer
import com.errerererrerer.roost.R
import com.errerererrerer.roost.commits.CommitRef
import com.errerererrerer.roost.notices.Notifier
import com.errerererrerer.roost.pairing.Pairing
import com.errerererrerer.roost.status.BotEntry
import kotlinx.coroutines.awaitCancellation

private data class ChatScrollSnapshot(
    val bot: String,
    val loaded: Boolean,
    val conversation: Conversation,
    val itemCount: Int
)

@Composable
internal fun chatViewModel(
    pairing: Pairing,
    bot: String,
    container: AppContainer
): ChatViewModel = viewModel(key = "${pairing.deviceId}_$bot") {
    ChatViewModel(bot, container.signedClient(pairing), container.chatStore, container.outgoingFiles)
}

@Composable
fun ChatScreen(
    pairing: Pairing,
    container: AppContainer,
    bots: List<BotEntry>,
    summaries: Map<String, ChatSummary>,
    bot: String?,
    onOpenBot: (String) -> Unit,
    onOpenCommit: (CommitRef) -> Unit,
    groupRunning: Boolean? = null,
    photos: Boolean? = null,
    modifier: Modifier = Modifier
) {
    if (bot == null) {
        ChatListScreen(
            bots = bots,
            summaries = summaries,
            onOpenBot = onOpenBot,
            modifier = modifier
        )
    } else {
        key(bot) {
            ChatConversation(
                pairing = pairing,
                container = container,
                bot = bot,
                groupRunning = groupRunning,
                photos = photos,
                onOpenCommit = onOpenCommit,
                modifier = modifier
            )
        }
    }
}

@Composable
private fun MessageInput(
    draft: String,
    loaded: Boolean,
    draftFiles: List<ChatFile>,
    addingFiles: Boolean,
    photos: Boolean?,
    onDraftChange: (String) -> Unit,
    onAddFiles: (List<FileSource>) -> Unit,
    onRemoveFile: (String) -> Unit,
    onSend: () -> Unit
) {
    Surface(
        modifier = Modifier.fillMaxWidth().padding(start = 12.dp, end = 12.dp, bottom = 8.dp),
        color = MaterialTheme.colorScheme.surfaceContainer,
        shape = RoundedCornerShape(26.dp),
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant)
    ) {
        Column(
            modifier = Modifier.fillMaxWidth().padding(8.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            Box(modifier = Modifier.padding(horizontal = 8.dp)) {
                DraftFiles(
                    files = draftFiles,
                    adding = addingFiles,
                    photos = photos,
                    onRemove = onRemoveFile
                )
            }
            BasicTextField(
                value = draft,
                onValueChange = onDraftChange,
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(min = 48.dp)
                    .padding(horizontal = 8.dp),
                textStyle = MaterialTheme.typography.bodyLarge.copy(
                    color = MaterialTheme.colorScheme.onSurface
                ),
                cursorBrush = SolidColor(MaterialTheme.colorScheme.primary),
                maxLines = 6,
                decorationBox = { innerTextField ->
                    Box(
                        modifier = Modifier.fillMaxWidth(),
                        contentAlignment = Alignment.TopStart
                    ) {
                        if (draft.isEmpty()) {
                            Text(
                                text = stringResource(R.string.chat_placeholder),
                                style = MaterialTheme.typography.bodyLarge,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                        innerTextField()
                    }
                }
            )
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                AttachFilesButton(onAddFiles = onAddFiles)
                FilledIconButton(
                    onClick = onSend,
                    enabled = loaded && !addingFiles,
                    shape = CircleShape,
                    colors = IconButtonDefaults.filledIconButtonColors(
                        containerColor = MaterialTheme.colorScheme.primary,
                        contentColor = MaterialTheme.colorScheme.onPrimary
                    ),
                    modifier = Modifier.size(48.dp)
                ) {
                    Icon(
                        painter = painterResource(R.drawable.ic_send),
                        contentDescription = stringResource(R.string.chat_send)
                    )
                }
            }
        }
    }
}

internal data class MessageChange(val prepended: Int, val added: Boolean, val ownAdded: Boolean)

internal fun messageChange(previous: List<ChatMessage>, current: List<ChatMessage>): MessageChange {
    val known = previous.toHashSet()
    val ids = previous.mapNotNullTo(HashSet()) { it.id }
    val jobs = previous.mapNotNullTo(HashSet()) { message ->
        message.jobId?.let { it to message.author }
    }
    fun isNew(message: ChatMessage): Boolean =
        message !in known && message.id !in ids && (message.jobId to message.author) !in jobs

    val prepended = if (previous.isEmpty()) 0 else current.takeWhile { isNew(it) }.size
    val later = if (prepended == current.size) current else current.drop(prepended)
    val new = later.filter { isNew(it) }
    return MessageChange(
        prepended = if (prepended == current.size) 0 else prepended,
        added = new.isNotEmpty(),
        ownAdded = new.any { it.origin == Origin.APP && it.author == Author.USER }
    )
}

@Composable
private fun ContextFill(percent: Int?) {
    if (percent == null) return
    val text = if (percent >= 80) R.string.chat_context_nearly_full else R.string.chat_context_fill
    Text(
        text = stringResource(text, percent),
        modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp),
        style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant
    )
}

@Composable
private fun ScrollToNewMessages(
    bot: String,
    state: ChatState,
    itemCount: Int,
    listState: LazyListState,
    atEnd: Boolean,
    scrollSnapshot: MutableState<ChatScrollSnapshot?>
) {
    LaunchedEffect(bot, state.loaded, state.conversation, itemCount) {
        val previous = scrollSnapshot.value
        val conversation = state.conversation
        val change = messageChange(
            previous?.conversation?.messages.orEmpty(),
            conversation.messages
        )
        val messagesChanged = previous != null && change.added
        val localMessageAdded = previous != null && change.ownAdded
        val queuedAdded = previous != null &&
            conversation.queued.size > previous.conversation.queued.size
        val listAdded = previous != null && itemCount - change.prepended > previous.itemCount
        val botChanged = previous == null || previous.bot != bot
        val firstLoad = state.loaded && (previous == null || !previous.loaded)
        val shouldScroll = itemCount > 0 && (
            botChanged || firstLoad ||
                queuedAdded || localMessageAdded ||
                ((messagesChanged || listAdded) && atEnd)
            )
        scrollSnapshot.value = ChatScrollSnapshot(bot, state.loaded, conversation, itemCount)
        if (shouldScroll) {
            listState.scrollToItem(itemCount - 1)
        } else if (change.prepended > 0 && listState.firstVisibleItemIndex == 0) {
            // Stay at the message that was at the top before older ones were added.
            listState.scrollToItem(change.prepended + if (conversation.hasOlder) 1 else 0)
        }
    }
}

@Composable
private fun ChatConversation(
    pairing: Pairing,
    container: AppContainer,
    bot: String,
    groupRunning: Boolean?,
    photos: Boolean?,
    onOpenCommit: (CommitRef) -> Unit,
    modifier: Modifier
) {
    val viewModel: ChatViewModel = chatViewModel(pairing, bot, container)
    val state by viewModel.state.collectAsStateWithLifecycle()
    val listState = rememberLazyListState()
    val lifecycleOwner = LocalLifecycleOwner.current
    val context = LocalContext.current
    val notifier = remember(context, container.languageManager) {
        Notifier(context, container.languageManager)
    }

    LaunchedEffect(lifecycleOwner, viewModel, bot) {
        lifecycleOwner.repeatOnLifecycle(Lifecycle.State.STARTED) {
            viewModel.watchRemote()
        }
    }

    LaunchedEffect(lifecycleOwner, viewModel, bot, notifier) {
        lifecycleOwner.repeatOnLifecycle(Lifecycle.State.STARTED) {
            try {
                notifier.cancelReply(bot)
                viewModel.setOpen(true)
                awaitCancellation()
            } finally {
                viewModel.setOpen(false)
            }
        }
    }

    val messages = state.conversation.messages
    val queued = state.conversation.queued
    val showProgress = !state.loaded || state.conversation.pendingJobId != null
    val hasOlder = state.conversation.hasOlder
    val itemCount = messages.size + queued.size +
        (if (hasOlder) 1 else 0) +
        (if (showProgress) 1 else 0) +
        (if (state.offline) 1 else 0) +
        (if (state.error != null) 1 else 0)
    val scrollSnapshot = remember { mutableStateOf<ChatScrollSnapshot?>(null) }
    val atEnd by remember {
        derivedStateOf {
            val layoutInfo = listState.layoutInfo
            val totalItems = layoutInfo.totalItemsCount
            totalItems == 0 ||
                layoutInfo.visibleItemsInfo.lastOrNull()?.index == totalItems - 1
        }
    }

    ScrollToNewMessages(
        bot = bot,
        state = state,
        itemCount = itemCount,
        listState = listState,
        atEnd = atEnd,
        scrollSnapshot = scrollSnapshot
    )

    Column(modifier = modifier.fillMaxSize().imePadding()) {
        ChatMessageList(
            messages = messages,
            older = OlderState(hasOlder, state.loadingOlder),
            summarizedBefore = state.context?.summarizedBefore,
            onLoadOlder = viewModel::loadOlder,
            queued = queued,
            showProgress = showProgress,
            offline = state.offline,
            errorState = state.error,
            detail = state.detail,
            listState = listState,
            onRemoveQueued = viewModel::removeQueued,
            onOpenCommit = onOpenCommit,
            modifier = Modifier.weight(1f)
        )
        if (groupRunning == true) {
            Text(
                text = stringResource(R.string.chat_group_running_warning),
                modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp),
                style = MaterialTheme.typography.bodySmall
            )
        }
        ContextFill(state.context?.percent)
        MessageInput(
            draft = state.draft,
            loaded = state.loaded,
            draftFiles = state.draftFiles,
            addingFiles = state.addingFiles,
            photos = photos,
            onDraftChange = viewModel::setDraft,
            onAddFiles = viewModel::addFiles,
            onRemoveFile = viewModel::removeDraftFile,
            onSend = viewModel::send
        )
    }
}
