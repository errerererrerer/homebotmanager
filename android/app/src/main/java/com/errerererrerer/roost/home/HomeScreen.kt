package com.errerererrerer.roost.home

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.SaveableStateHolder
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.fragment.app.FragmentActivity
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.errerererrerer.roost.AppContainer
import com.errerererrerer.roost.R
import com.errerererrerer.roost.commits.CommitListScreen
import com.errerererrerer.roost.commits.CommitScreen
import com.errerererrerer.roost.commits.commitRef
import com.errerererrerer.roost.approvals.ApprovalsScreen
import com.errerererrerer.roost.chat.ChatScreen
import com.errerererrerer.roost.chat.ChatSummary
import com.errerererrerer.roost.chat.chatViewModel
import com.errerererrerer.roost.chat.selectBot
import com.errerererrerer.roost.chat.shouldShowChatBottomBar
import com.errerererrerer.roost.language.LanguageManager
import com.errerererrerer.roost.language.LanguageOption
import com.errerererrerer.roost.mode.ModeCard
import com.errerererrerer.roost.mode.ModeState
import com.errerererrerer.roost.mode.ModeViewModel
import com.errerererrerer.roost.notices.NoticeService
import com.errerererrerer.roost.notices.NoticeTarget
import com.errerererrerer.roost.pairing.Pairing
import com.errerererrerer.roost.security.ApprovalPrompt
import com.errerererrerer.roost.status.BotEntry
import com.errerererrerer.roost.status.ModelInfo
import com.errerererrerer.roost.status.PlanHistoryScreen
import com.errerererrerer.roost.status.StatusScreen
import com.errerererrerer.roost.status.StatusState
import com.errerererrerer.roost.status.StatusViewModel
import com.errerererrerer.roost.status.statusInterval
import com.errerererrerer.roost.theme.AppearanceManager
import com.errerererrerer.roost.theme.AppearanceOption
import com.errerererrerer.roost.usage.UsageScreen
import com.errerererrerer.roost.usage.UsageViewModel

@Composable
fun HomeScreen(
    pairing: Pairing,
    languageManager: LanguageManager,
    onLanguageChange: (LanguageOption) -> Unit,
    appearanceManager: AppearanceManager,
    onAppearanceChange: (AppearanceOption) -> Unit,
    container: AppContainer,
    activity: FragmentActivity,
    onUnpair: () -> Unit,
    modifier: Modifier = Modifier
) {
    val statusViewModel: StatusViewModel = viewModel(key = pairing.deviceId) {
        StatusViewModel(container.botListStore) { container.signedClient(pairing).get("/v1/status") }
    }
    val bots by statusViewModel.bots.collectAsStateWithLifecycle()
    val statusState by statusViewModel.state.collectAsStateWithLifecycle()
    val noticeTarget by container.noticeTarget.collectAsStateWithLifecycle()
    val usageViewModel: UsageViewModel = viewModel(key = "usage_${pairing.deviceId}") {
        UsageViewModel { container.signedClient(pairing).get("/v1/usage") }
    }
    val modeViewModel: ModeViewModel = viewModel(key = "mode_${pairing.deviceId}") {
        ModeViewModel(container.signedClient(pairing))
    }
    val lifecycleOwner = LocalLifecycleOwner.current
    val showSettings = rememberSaveable { mutableStateOf(false) }
    val showHistory = rememberSaveable { mutableStateOf(false) }
    val showCommits = rememberSaveable { mutableStateOf(false) }
    val openCommit = rememberSaveable { mutableStateOf<String?>(null) }
    val subScreenOpen = showHistory.value || showCommits.value || openCommit.value != null
    val requestedBot = (noticeTarget as? NoticeTarget.Chat)?.bot
    val selectedBot = rememberSaveable { mutableStateOf<String?>(null) }
    val bot = selectBot(bots, selectedBot.value, requestedBot)
    val showNewConversationDialog = rememberSaveable { mutableStateOf(false) }
    val onRequestHandled = { container.noticeTarget.value = null }
    val watchUnread = shouldWatchUnread(showSettings.value, subScreenOpen)
    // The activity ViewModelStore keeps one model for each device and bot key.
    val summaries = bots.map { entry ->
        key(entry.name) {
            val botViewModel = chatViewModel(pairing, entry.name, container)
            val summary by botViewModel.summary.collectAsStateWithLifecycle(initialValue = ChatSummary())
            LaunchedEffect(lifecycleOwner, botViewModel, watchUnread) {
                if (watchUnread) {
                    lifecycleOwner.repeatOnLifecycle(Lifecycle.State.STARTED) {
                        botViewModel.watchRemote(15_000)
                    }
                }
            }
            entry.name to summary
        }
    }.toMap()
    val totalUnread = summaries.values.sumOf { it.unread }
    val modeState by modeViewModel.state.collectAsStateWithLifecycle()
    val showModeDialog = remember { mutableStateOf(false) }
    val requestedMode = rememberSaveable { mutableStateOf<String?>(null) }
    val selectedTab = rememberSaveable { mutableStateOf(HomeTab.STATUS) }
    val approvalsEnabled = statusState.status?.approvals ?: true
    val displayedTab = if (!approvalsEnabled && selectedTab.value == HomeTab.APPROVALS) {
        HomeTab.STATUS
    } else {
        selectedTab.value
    }
    LaunchedEffect(approvalsEnabled, selectedTab.value) {
        if (!approvalsEnabled && selectedTab.value == HomeTab.APPROVALS) {
            selectedTab.value = HomeTab.STATUS
        }
    }
    LaunchedEffect(pairing.deviceId, container.noticeStore, activity) {
        if (container.noticeStore.enabled()) {
            NoticeService.start(activity)
        }
    }
    LaunchedEffect(noticeTarget) {
        if (noticeTarget != null) {
            showSettings.value = false
            showHistory.value = false
            showCommits.value = false
            openCommit.value = null
        }
        when (val target = noticeTarget) {
            is NoticeTarget.Approvals -> {
                selectedTab.value = HomeTab.APPROVALS
                container.noticeTarget.value = null
            }
            is NoticeTarget.Chat -> {
                selectedTab.value = HomeTab.CHAT
            }
            null -> Unit
        }
    }
    LaunchedEffect(bots, bot, requestedBot) {
        if (bots.isNotEmpty()) {
            selectedBot.value = bot
            if (requestedBot != null) {
                onRequestHandled()
            }
        }
    }
    LaunchedEffect(bot) {
        showNewConversationDialog.value = false
    }
    val chatSaveableStateHolder = rememberSaveableStateHolder()
    val usageScrollState = rememberScrollState()
    val approvalPrompt = remember(activity) { ApprovalPrompt(activity) }
    val unlockTitle = stringResource(R.string.mode_unlock_title)

    LaunchedEffect(modeState) {
        if (modeState is ModeState.Done) {
            statusViewModel.refresh()
        }
    }

    val watchStatus = shouldWatchStatus(
        tab = displayedTab,
        statusLoaded = statusState.status != null,
        settingsOpen = showSettings.value,
        historyOpen = subScreenOpen
    )
    val watchUsage = shouldWatchUsage(
        tab = selectedTab.value,
        settingsOpen = showSettings.value || subScreenOpen
    )
    val currentStatusInterval = statusInterval(if (showSettings.value) HomeTab.STATUS else displayedTab)

    LaunchedEffect(lifecycleOwner, statusViewModel, watchStatus, currentStatusInterval) {
        if (watchStatus) {
            lifecycleOwner.repeatOnLifecycle(Lifecycle.State.STARTED) {
                statusViewModel.watch(currentStatusInterval)
            }
        }
    }

    LaunchedEffect(lifecycleOwner, usageViewModel, watchUsage) {
        if (watchUsage) {
            lifecycleOwner.repeatOnLifecycle(Lifecycle.State.STARTED) {
                usageViewModel.watch()
            }
        }
    }

    HomeContent(
        modifier = modifier,
        pairing = pairing,
        languageManager = languageManager,
        onLanguageChange = onLanguageChange,
        appearanceManager = appearanceManager,
        onAppearanceChange = onAppearanceChange,
        container = container,
        activity = activity,
        statusViewModel = statusViewModel,
        usageViewModel = usageViewModel,
        modeViewModel = modeViewModel,
        bots = bots,
        summaries = summaries,
        selectedBot = selectedBot,
        bot = bot,
        showNewConversationDialog = showNewConversationDialog,
        statusState = statusState,
        totalUnread = totalUnread,
        modeState = modeState,
        requestedMode = requestedMode,
        showModeDialog = showModeDialog,
        showSettings = showSettings,
        showHistory = showHistory,
        showCommits = showCommits,
        openCommit = openCommit,
        selectedTab = selectedTab,
        displayedTab = displayedTab,
        approvalsEnabled = approvalsEnabled,
        onUnpair = onUnpair,
        chatSaveableStateHolder = chatSaveableStateHolder,
        usageScrollState = usageScrollState
    )

    HomeDialogs(
        pairing = pairing,
        container = container,
        bot = bot,
        showNewConversationDialog = showNewConversationDialog,
        showModeDialog = showModeDialog,
        requestedMode = requestedMode,
        modeViewModel = modeViewModel,
        approvalPrompt = approvalPrompt,
        unlockTitle = unlockTitle
    )
}

@Composable
private fun HomeContent(
    modifier: Modifier,
    pairing: Pairing,
    languageManager: LanguageManager,
    onLanguageChange: (LanguageOption) -> Unit,
    appearanceManager: AppearanceManager,
    onAppearanceChange: (AppearanceOption) -> Unit,
    container: AppContainer,
    activity: FragmentActivity,
    statusViewModel: StatusViewModel,
    usageViewModel: UsageViewModel,
    modeViewModel: ModeViewModel,
    bots: List<BotEntry>,
    summaries: Map<String, ChatSummary>,
    selectedBot: MutableState<String?>,
    bot: String?,
    showNewConversationDialog: MutableState<Boolean>,
    statusState: StatusState,
    totalUnread: Int,
    modeState: ModeState,
    requestedMode: MutableState<String?>,
    showModeDialog: MutableState<Boolean>,
    showSettings: MutableState<Boolean>,
    showHistory: MutableState<Boolean>,
    showCommits: MutableState<Boolean>,
    openCommit: MutableState<String?>,
    selectedTab: MutableState<HomeTab>,
    displayedTab: HomeTab,
    approvalsEnabled: Boolean,
    onUnpair: () -> Unit,
    chatSaveableStateHolder: SaveableStateHolder,
    usageScrollState: ScrollState
) {
    val chatBot = if (displayedTab == HomeTab.CHAT) bot else null
    val chatEntry = bots.firstOrNull { it.name == chatBot }
    val commit = commitRef(openCommit.value)
    val tabVisible = !showSettings.value && !showHistory.value && !showCommits.value && commit == null
    BackHandler(
        enabled = tabVisible &&
            displayedTab == HomeTab.CHAT && bot != null && bots.size > 1 &&
            !showNewConversationDialog.value
    ) {
        selectedBot.value = null
    }
    val modeCard: @Composable (currentMode: String, models: List<ModelInfo>, readOnly: Boolean) -> Unit =
        { currentMode, models, readOnly ->
            ModeCard(
                state = modeState,
                currentMode = currentMode,
                models = models,
                targetMode = requestedMode.value,
                onSwitch = { mode ->
                    requestedMode.value = mode
                    showModeDialog.value = true
                },
                onDismiss = modeViewModel::dismiss,
                readOnly = readOnly,
                modifier = Modifier.fillMaxWidth()
            )
        }
    Column(modifier = modifier.fillMaxSize()) {
        if (showSettings.value) {
            SettingsScreen(
                pairing = pairing,
                languageManager = languageManager,
                onLanguageChange = onLanguageChange,
                appearanceManager = appearanceManager,
                onAppearanceChange = onAppearanceChange,
                noticeStore = container.noticeStore,
                statusState = statusState,
                onScan = statusViewModel::refresh,
                modeCard = modeCard,
                modeDialogOpen = showModeDialog.value,
                onBack = { showSettings.value = false },
                onUnpair = onUnpair,
                modifier = Modifier.weight(1f)
            )
        } else if (showHistory.value) {
            PlanHistoryScreen(
                pairing = pairing,
                container = container,
                onBack = { showHistory.value = false },
                modifier = Modifier.weight(1f)
            )
        } else if (commit != null) {
            CommitScreen(
                pairing = pairing,
                container = container,
                commit = commit,
                onOpenList = {
                    openCommit.value = null
                    showCommits.value = true
                },
                onBack = { openCommit.value = null },
                modifier = Modifier.weight(1f)
            )
        } else if (showCommits.value) {
            CommitListScreen(
                pairing = pairing,
                container = container,
                onOpen = { openCommit.value = it.path },
                onBack = { showCommits.value = false },
                modifier = Modifier.weight(1f)
            )
        } else {
            HomeTopBar(
                title = chatEntry?.label ?: homeTabTitle(displayedTab),
                onOpenSettings = { showSettings.value = true },
                onBack = if (chatBot != null && bots.size > 1) {
                    { selectedBot.value = null }
                } else {
                    null
                },
                onNewConversation = if (chatBot != null) {
                    { showNewConversationDialog.value = true }
                } else {
                    null
                },
                newConversationEnabled = chatBot?.let { summaries[it]?.newConversationEnabled } ?: false,
                titleStyle = if (chatBot != null) {
                    MaterialTheme.typography.titleLarge
                } else {
                    MaterialTheme.typography.headlineSmall
                }
            )
        }
        if (tabVisible && displayedTab == HomeTab.STATUS) {
            StatusScreen(
                viewModel = statusViewModel,
                onPairAgain = onUnpair,
                onOpenHistory = { showHistory.value = true },
                onOpenCommits = { showCommits.value = true },
                modeCard = modeCard,
                modifier = Modifier.weight(1f)
            )
        } else if (tabVisible && displayedTab == HomeTab.CHAT) {
            ChatSaveableStateProvider(
                holder = chatSaveableStateHolder,
                key = pairing.deviceId
            ) {
                ChatScreen(
                    pairing = pairing,
                    container = container,
                    bots = bots,
                    summaries = summaries,
                    bot = bot,
                    onOpenBot = { selectedBot.value = it },
                    onOpenCommit = { openCommit.value = it.path },
                    groupRunning = if (statusState.status?.approvals == false) {
                        null
                    } else {
                        statusState.status?.groupRunning
                    },
                    photos = statusState.status?.photos,
                    modifier = Modifier.weight(1f)
                )
            }
        } else if (tabVisible && displayedTab == HomeTab.USAGE) {
            UsageScreen(
                viewModel = usageViewModel,
                onPairAgain = onUnpair,
                scrollState = usageScrollState,
                botLabels = bots.associate { it.name to it.label },
                modifier = Modifier.weight(1f)
            )
        } else if (tabVisible && displayedTab == HomeTab.APPROVALS && approvalsEnabled) {
            ApprovalsScreen(
                pairing = pairing,
                container = container,
                activity = activity,
                modifier = Modifier.weight(1f)
            )
        }
        if (tabVisible &&
            (displayedTab != HomeTab.CHAT || shouldShowChatBottomBar(bot, bots.size))
        ) {
            HomeNavigationBar(
                selected = displayedTab,
                approvalsEnabled = approvalsEnabled,
                totalUnread = totalUnread,
                onSelect = { selectedTab.value = it }
            )
        }
    }
}

@Composable
private fun ChatSaveableStateProvider(
    holder: SaveableStateHolder,
    key: String,
    content: @Composable () -> Unit
) {
    holder.SaveableStateProvider(key = key, content = content)
}

@Composable
private fun HomeDialogs(
    pairing: Pairing,
    container: AppContainer,
    bot: String?,
    showNewConversationDialog: MutableState<Boolean>,
    showModeDialog: MutableState<Boolean>,
    requestedMode: MutableState<String?>,
    modeViewModel: ModeViewModel,
    approvalPrompt: ApprovalPrompt,
    unlockTitle: String
) {
    val mode = requestedMode.value
    if (showModeDialog.value && mode != null) {
        ConfirmDialog(
            title = R.string.mode_confirm_title,
            message = R.string.mode_confirm_message,
            confirm = R.string.mode_confirm,
            onConfirm = {
                showModeDialog.value = false
                modeViewModel.switchTo(mode) { signature ->
                    approvalPrompt.unlock(signature, unlockTitle)
                }
            },
            onDismiss = { showModeDialog.value = false }
        )
    }
    key(bot) {
        if (showNewConversationDialog.value && bot != null) {
            val viewModel = chatViewModel(pairing, bot, container)
            ConfirmDialog(
                title = R.string.chat_new_conversation_title,
                message = R.string.chat_new_conversation_message,
                confirm = R.string.chat_new_conversation_confirm,
                onConfirm = {
                    showNewConversationDialog.value = false
                    viewModel.newConversation()
                },
                onDismiss = { showNewConversationDialog.value = false }
            )
        }
    }
}
