package com.errerererrerer.homebotmanager.chat

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.PrimaryScrollableTabRow
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.errerererrerer.homebotmanager.AppContainer
import com.errerererrerer.homebotmanager.R
import com.errerererrerer.homebotmanager.home.ConfirmDialog
import com.errerererrerer.homebotmanager.notices.Notifier
import com.errerererrerer.homebotmanager.pairing.Pairing
import com.errerererrerer.homebotmanager.status.BotEntry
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
    groupRunning: Boolean? = null,
    photos: Boolean? = null,
    unreadByBot: Map<String, Int> = emptyMap(),
    requestedBot: String? = null,
    onRequestHandled: () -> Unit = {},
    modifier: Modifier = Modifier
) {
    val selectedBot = rememberSaveable { mutableStateOf<String?>(null) }
    val bot = selectBot(bots, selectedBot.value)
    LaunchedEffect(bot) {
        if (selectedBot.value != bot) {
            selectedBot.value = bot
        }
    }
    LaunchedEffect(bots, requestedBot) {
        val requested = requestedBot
        if (requested == null || bots.isEmpty()) return@LaunchedEffect
        if (bots.any { it.name == requested }) {
            selectedBot.value = requested
        }
        onRequestHandled()
    }
    if (bot == null) {
        Column(modifier = modifier.fillMaxSize().imePadding()) {
            Text(
                text = stringResource(R.string.chat_no_bots),
                modifier = Modifier.padding(16.dp)
            )
        }
    } else {
        key(bot) {
            ChatConversation(
                pairing = pairing,
                container = container,
                bots = bots,
                bot = bot,
                onSelectBot = { selectedBot.value = it },
                groupRunning = groupRunning,
                photos = photos,
                unreadByBot = unreadByBot,
                modifier = modifier
            )
        }
    }
}

@Composable
private fun NewConversationDialog(
    onConfirm: () -> Unit,
    onDismiss: () -> Unit
) {
    ConfirmDialog(
        title = R.string.chat_new_conversation_title,
        message = R.string.chat_new_conversation_message,
        confirm = R.string.chat_new_conversation_confirm,
        onConfirm = onConfirm,
        onDismiss = onDismiss
    )
}

@Composable
private fun MessageInput(
    draft: String,
    loaded: Boolean,
    sending: Boolean,
    draftFiles: List<ChatFile>,
    addingFiles: Boolean,
    photos: Boolean?,
    onDraftChange: (String) -> Unit,
    onAddFiles: (List<FileSource>) -> Unit,
    onRemoveFile: (String) -> Unit,
    onSend: () -> Unit,
    onNewConversation: () -> Unit
) {
    Column(modifier = Modifier.fillMaxWidth()) {
        DraftFiles(
            files = draftFiles,
            adding = addingFiles,
            photos = photos,
            onRemove = onRemoveFile
        )
        Row(
            modifier = Modifier.fillMaxWidth().padding(8.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            OutlinedTextField(
                value = draft,
                onValueChange = onDraftChange,
                modifier = Modifier.weight(1f),
                placeholder = { Text(text = stringResource(R.string.chat_placeholder)) },
                maxLines = 4
            )
            AttachFilesButton(onAddFiles = onAddFiles)
            Button(
                onClick = onSend,
                enabled = loaded && !addingFiles
            ) {
                Text(text = stringResource(R.string.chat_send))
            }
        }
        TextButton(
            onClick = onNewConversation,
            enabled = loaded && !sending,
            modifier = Modifier.padding(horizontal = 8.dp)
        ) {
            Text(text = stringResource(R.string.chat_new_conversation))
        }
    }
}

@Composable
private fun BotTabs(
    bots: List<BotEntry>,
    bot: String,
    unreadByBot: Map<String, Int>,
    onSelectBot: (String) -> Unit
) {
    PrimaryScrollableTabRow(
        selectedTabIndex = bots.indexOfFirst { it.name == bot }
    ) {
        bots.forEach { item ->
            Tab(
                selected = item.name == bot,
                onClick = { onSelectBot(item.name) },
                text = {
                    Row(
                        horizontalArrangement = Arrangement.spacedBy(4.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text(text = item.label)
                        UnreadBadge(count = unreadByBot[item.name] ?: 0)
                    }
                }
            )
        }
    }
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
        val previousMessages = previous?.conversation?.messages.orEmpty()
        val messagesChanged = previous != null && conversation.messages != previousMessages
        val localMessageAdded = messagesChanged && conversation.messages.any { message ->
            message.origin == Origin.APP && message.author == Author.USER &&
                message !in previousMessages
        }
        val queuedAdded = previous != null &&
            conversation.queued.size > previous.conversation.queued.size
        val listAdded = previous != null && itemCount > previous.itemCount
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
        }
    }
}

@Composable
private fun ChatConversation(
    pairing: Pairing,
    container: AppContainer,
    bots: List<BotEntry>,
    bot: String,
    onSelectBot: (String) -> Unit,
    groupRunning: Boolean?,
    photos: Boolean?,
    unreadByBot: Map<String, Int>,
    modifier: Modifier
) {
    val viewModel: ChatViewModel = chatViewModel(pairing, bot, container)
    val state by viewModel.state.collectAsStateWithLifecycle()
    val listState = rememberLazyListState()
    val showNewConversationDialog = remember { mutableStateOf(false) }
    val lifecycleOwner = LocalLifecycleOwner.current
    val context = LocalContext.current
    val notifier = remember(context) { Notifier(context.applicationContext) }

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
    val itemCount = messages.size + queued.size +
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
        BotTabs(
            bots = bots,
            bot = bot,
            unreadByBot = unreadByBot,
            onSelectBot = onSelectBot
        )
        ChatMessageList(
            messages = messages,
            queued = queued,
            showProgress = showProgress,
            offline = state.offline,
            errorState = state.error,
            detail = state.detail,
            listState = listState,
            onRemoveQueued = viewModel::removeQueued,
            modifier = Modifier.weight(1f)
        )
        if (groupRunning == true) {
            Text(
                text = stringResource(R.string.chat_group_running_warning),
                modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp),
                style = MaterialTheme.typography.bodySmall
            )
        }
        MessageInput(
            draft = state.draft,
            loaded = state.loaded,
            sending = state.sending,
            draftFiles = state.draftFiles,
            addingFiles = state.addingFiles,
            photos = photos,
            onDraftChange = viewModel::setDraft,
            onAddFiles = viewModel::addFiles,
            onRemoveFile = viewModel::removeDraftFile,
            onSend = viewModel::send,
            onNewConversation = { showNewConversationDialog.value = true }
        )
    }

    if (showNewConversationDialog.value) {
        NewConversationDialog(
            onConfirm = {
                showNewConversationDialog.value = false
                viewModel.newConversation()
            },
            onDismiss = { showNewConversationDialog.value = false }
        )
    }
}
