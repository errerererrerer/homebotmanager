package com.errerererrerer.roost.home

import android.content.Context
import android.content.pm.PackageManager
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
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
import androidx.compose.ui.unit.dp
import com.errerererrerer.roost.R
import com.errerererrerer.roost.language.LanguageManager
import com.errerererrerer.roost.language.LanguageOption
import com.errerererrerer.roost.language.LanguageSelector
import com.errerererrerer.roost.notices.NoticeCard
import com.errerererrerer.roost.notices.NoticeStore
import com.errerererrerer.roost.pairing.Pairing

@Composable
fun SettingsScreen(
    pairing: Pairing,
    languageManager: LanguageManager,
    onLanguageChange: (LanguageOption) -> Unit,
    noticeStore: NoticeStore,
    onBack: () -> Unit,
    onUnpair: () -> Unit,
    modifier: Modifier = Modifier
) {
    val context = LocalContext.current
    val versionName = remember(context) { packageVersionName(context) }
    val versionText = versionName ?: stringResource(R.string.settings_version_unknown)
    val showUnpairDialog = rememberSaveable { mutableStateOf(false) }
    BackHandler(enabled = !showUnpairDialog.value, onBack = onBack)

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
            LanguageSelector(
                languageManager = languageManager,
                onSelect = onLanguageChange,
                modifier = Modifier.fillMaxWidth()
            )
            NoticeCard(store = noticeStore, modifier = Modifier.fillMaxWidth())
            Text(
                text = stringResource(R.string.server_address),
                style = MaterialTheme.typography.titleMedium
            )
            Text(text = pairing.address.baseUrl)
            Button(
                onClick = { showUnpairDialog.value = true },
                modifier = Modifier.fillMaxWidth()
            ) {
                Text(text = stringResource(R.string.unpair))
            }
            Text(
                text = stringResource(R.string.settings_version, versionText),
                style = MaterialTheme.typography.bodySmall,
                modifier = Modifier.padding(top = 8.dp)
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

private fun packageVersionName(context: Context): String? {
    val packageInfo = try {
        context.packageManager.getPackageInfo(context.packageName, 0)
    } catch (_: PackageManager.NameNotFoundException) {
        return null
    }
    return packageInfo.versionName
}
