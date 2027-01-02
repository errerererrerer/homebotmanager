package com.errerererrerer.roost.home

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.errerererrerer.roost.R
import com.errerererrerer.roost.language.LanguageManager
import com.errerererrerer.roost.language.LanguageOption
import com.errerererrerer.roost.language.LanguageSelector
import com.errerererrerer.roost.notices.NoticeCard
import com.errerererrerer.roost.notices.NoticeStore
import com.errerererrerer.roost.pairing.Pairing
import com.errerererrerer.roost.status.ModelInfo
import com.errerererrerer.roost.status.StatusState
import com.errerererrerer.roost.status.appVersionName
import com.errerererrerer.roost.theme.AppearanceManager
import com.errerererrerer.roost.theme.AppearanceOption
import com.errerererrerer.roost.theme.AppearanceSelector
import com.errerererrerer.roost.theme.RoostCard
import com.errerererrerer.roost.theme.SecondaryButton
import com.errerererrerer.roost.theme.SectionTitle

@Composable
fun SettingsScreen(
    pairing: Pairing,
    languageManager: LanguageManager,
    onLanguageChange: (LanguageOption) -> Unit,
    appearanceManager: AppearanceManager,
    onAppearanceChange: (AppearanceOption) -> Unit,
    noticeStore: NoticeStore,
    statusState: StatusState,
    onScan: () -> Unit,
    modeCard: @Composable (currentMode: String, models: List<ModelInfo>, readOnly: Boolean) -> Unit,
    modeDialogOpen: Boolean,
    onOpenSetup: () -> Unit,
    onBack: () -> Unit,
    onUnpair: () -> Unit,
    modifier: Modifier = Modifier
) {
    val context = LocalContext.current
    val versionName = remember(context) { appVersionName(context) }
    val versionText = versionName ?: stringResource(R.string.settings_version_unknown)
    val showUnpairDialog = rememberSaveable { mutableStateOf(false) }
    BackHandler(enabled = !showUnpairDialog.value && !modeDialogOpen, onBack = onBack)

    Column(modifier = modifier.fillMaxSize().imePadding()) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            IconButton(onClick = onBack) {
                Icon(
                    painter = painterResource(R.drawable.ic_back),
                    contentDescription = stringResource(R.string.settings_back)
                )
            }
            Text(
                text = stringResource(R.string.settings_title),
                modifier = Modifier.weight(1f),
                style = MaterialTheme.typography.headlineSmall
            )
        }
        Column(
            modifier = Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            SectionTitle(text = stringResource(R.string.settings_general))
            RoostCard(modifier = Modifier.fillMaxWidth()) {
                LanguageSelector(
                    languageManager = languageManager,
                    onSelect = onLanguageChange,
                    modifier = Modifier.fillMaxWidth()
                )
                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                AppearanceSelector(
                    appearanceManager = appearanceManager,
                    onSelect = onAppearanceChange,
                    modifier = Modifier.fillMaxWidth()
                )
                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                NoticeCard(store = noticeStore, modifier = Modifier.fillMaxWidth())
            }
            val status = statusState.status
            if (status?.approvals == true) {
                SectionTitle(text = stringResource(R.string.setup_title))
                RoostCard(modifier = Modifier.fillMaxWidth()) {
                    Text(text = stringResource(R.string.setup_about))
                    SecondaryButton(
                        text = stringResource(R.string.setup_open),
                        onClick = onOpenSetup,
                        modifier = Modifier.fillMaxWidth()
                    )
                }
            }
            if (status != null) {
                SectionTitle(text = stringResource(R.string.mode_title))
                RoostCard(modifier = Modifier.fillMaxWidth()) {
                    if (status.models.isEmpty()) {
                        Text(text = stringResource(R.string.model_empty))
                        SecondaryButton(
                            text = stringResource(R.string.model_scan),
                            onClick = onScan,
                            modifier = Modifier.fillMaxWidth(),
                            enabled = !statusState.loading
                        )
                    } else {
                        if (status.mode == "mixed") {
                            Text(
                                text = stringResource(R.string.model_mixed),
                                style = MaterialTheme.typography.titleMedium
                            )
                        }
                        modeCard(status.mode, status.models, false)
                    }
                }
            }
            SectionTitle(text = stringResource(R.string.settings_phone))
            RoostCard(modifier = Modifier.fillMaxWidth()) {
                Text(
                    text = stringResource(R.string.server_address),
                    style = MaterialTheme.typography.titleMedium
                )
                Text(text = pairing.address.baseUrl)
                OutlinedButton(
                    onClick = { showUnpairDialog.value = true },
                    modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp),
                    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
                    colors = ButtonDefaults.outlinedButtonColors(
                        contentColor = MaterialTheme.colorScheme.error
                    )
                ) {
                    Text(text = stringResource(R.string.unpair))
                }
            }
            Text(
                text = listOfNotNull(
                    stringResource(R.string.settings_version, versionText),
                    status?.server?.version?.let { stringResource(R.string.settings_server_version, it) }
                ).joinToString("\n"),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
                textAlign = TextAlign.Center
            )
        }
    }

    if (showUnpairDialog.value) {
        ConfirmDialog(
            title = R.string.unpair_dialog_title,
            message = R.string.unpair_dialog_message,
            confirm = R.string.unpair_confirm,
            onConfirm = {
                showUnpairDialog.value = false
                onUnpair()
            },
            onDismiss = { showUnpairDialog.value = false }
        )
    }
}
