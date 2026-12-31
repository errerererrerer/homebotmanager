package com.errerererrerer.roost.home

import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.rememberScrollState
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
import com.errerererrerer.roost.approvals.ApprovalsScreen
import com.errerererrerer.roost.chat.ChatScreen
import com.errerererrerer.roost.chat.chatViewModel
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
import com.errerererrerer.roost.status.PlanHistoryScreen
import com.errerererrerer.roost.status.StatusScreen
import com.errerererrerer.roost.status.StatusState
import com.errerererrerer.roost.status.StatusViewModel
import com.errerererrerer.roost.status.statusInterval
import com.errerererrerer.roost.usage.UsageScreen
import com.errerererrerer.roost.usage.UsageViewModel

@Composable
fun HomeScreen(
    pairing: Pairing,
    languageManager: LanguageManager,
    onLanguageChange: (LanguageOption) -> Unit,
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
    val watchUnread = shouldWatchStatus(
        tab = HomeTab.CHAT,
        statusLoaded = statusState.status != null,
        settingsOpen = showSettings.value || showHistory.value
    )
    // The activity ViewModelStore keeps one model for each device and bot key.
    val unreadByBot = bots.map { bot ->
        key(bot.name) {
            val botViewModel = chatViewModel(pairing, bot.name, container)
            val unread by botViewModel.unread.collectAsStateWithLifecycle(initialValue = 0)
            LaunchedEffect(lifecycleOwner, botViewModel, watchUnread) {
                if (watchUnread) {
                    lifecycleOwner.repeatOnLifecycle(Lifecycle.State.STARTED) {
                        botViewModel.watchRemote(15_000)
                    }
                }
            }
            bot.name to unread
        }
    }.toMap()
    val totalUnread = unreadByBot.values.sum()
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
        settingsOpen = showSettings.value || showHistory.value
    )
    val watchUsage = shouldWatchUsage(
        tab = selectedTab.value,
        settingsOpen = showSettings.value || showHistory.value
    )
    val currentStatusInterval = statusInterval(displayedTab)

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
        container = container,
        activity = activity,
        statusViewModel = statusViewModel,
        usageViewModel = usageViewModel,
        modeViewModel = modeViewModel,
        bots = bots,
        statusState = statusState,
        unreadByBot = unreadByBot,
        totalUnread = totalUnread,
        modeState = modeState,
        requestedMode = requestedMode,
        showModeDialog = showModeDialog,
        showSettings = showSettings,
        showHistory = showHistory,
        selectedTab = selectedTab,
        noticeTarget = noticeTarget,
        displayedTab = displayedTab,
        approvalsEnabled = approvalsEnabled,
        onUnpair = onUnpair,
        chatSaveableStateHolder = chatSaveableStateHolder,
        usageScrollState = usageScrollState
    )

    HomeDialogs(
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
    container: AppContainer,
    activity: FragmentActivity,
    statusViewModel: StatusViewModel,
    usageViewModel: UsageViewModel,
    modeViewModel: ModeViewModel,
    bots: List<BotEntry>,
    statusState: StatusState,
    unreadByBot: Map<String, Int>,
    totalUnread: Int,
    modeState: ModeState,
    requestedMode: MutableState<String?>,
    showModeDialog: MutableState<Boolean>,
    showSettings: MutableState<Boolean>,
    showHistory: MutableState<Boolean>,
    selectedTab: MutableState<HomeTab>,
    noticeTarget: NoticeTarget?,
    displayedTab: HomeTab,
    approvalsEnabled: Boolean,
    onUnpair: () -> Unit,
    chatSaveableStateHolder: SaveableStateHolder,
    usageScrollState: ScrollState
) {
    Column(modifier = modifier.fillMaxSize()) {
        if (showSettings.value) {
            SettingsScreen(
                pairing = pairing,
                languageManager = languageManager,
                onLanguageChange = onLanguageChange,
                noticeStore = container.noticeStore,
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
        } else {
            HomeTopBar(
                title = homeTabTitle(displayedTab),
                onOpenSettings = { showSettings.value = true }
            )
        }
        if (!showSettings.value && !showHistory.value && displayedTab == HomeTab.STATUS) {
            StatusScreen(
                viewModel = statusViewModel,
                onPairAgain = onUnpair,
                onOpenHistory = { showHistory.value = true },
                modeCard = { currentMode, models ->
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
                        modifier = Modifier.fillMaxWidth()
                    )
                },
                modifier = Modifier.weight(1f)
            )
        } else if (!showSettings.value && !showHistory.value && displayedTab == HomeTab.CHAT) {
            chatSaveableStateHolder.SaveableStateProvider(key = pairing.deviceId) {
                ChatScreen(
                    pairing = pairing,
                    container = container,
                    bots = bots,
                    groupRunning = if (statusState.status?.approvals == false) {
                        null
                    } else {
                        statusState.status?.groupRunning
                    },
                    unreadByBot = unreadByBot,
                    photos = statusState.status?.photos,
                    requestedBot = (noticeTarget as? NoticeTarget.Chat)?.bot,
                    onRequestHandled = { container.noticeTarget.value = null },
                    modifier = Modifier.weight(1f)
                )
            }
        } else if (!showSettings.value && !showHistory.value && displayedTab == HomeTab.USAGE) {
            UsageScreen(
                viewModel = usageViewModel,
                onPairAgain = onUnpair,
                scrollState = usageScrollState,
                botLabels = bots.associate { it.name to it.label },
                modifier = Modifier.weight(1f)
            )
        } else if (!showSettings.value && !showHistory.value && displayedTab == HomeTab.APPROVALS && approvalsEnabled) {
            ApprovalsScreen(
                pairing = pairing,
                container = container,
                activity = activity,
                modifier = Modifier.weight(1f)
            )
        }
        if (!showSettings.value && !showHistory.value) {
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
private fun HomeDialogs(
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
}
