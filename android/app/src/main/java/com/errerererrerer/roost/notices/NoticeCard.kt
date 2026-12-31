package com.errerererrerer.roost.notices

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.errerererrerer.roost.R
import kotlinx.coroutines.launch

@Composable
fun NoticeCard(store: NoticeStore, modifier: Modifier = Modifier) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val enabledState = remember { mutableStateOf<Boolean?>(null) }
    val denied = remember { mutableStateOf(false) }

    LaunchedEffect(store) {
        enabledState.value = store.enabled()
    }

    fun updateEnabled(value: Boolean) {
        scope.launch {
            store.setEnabled(value)
            if (value) {
                NoticeService.start(context)
            } else {
                NoticeService.stop(context)
            }
            enabledState.value = value
        }
    }

    val permissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        denied.value = !granted
        updateEnabled(granted)
    }

    val currentEnabled = enabledState.value
    Column(modifier = modifier.fillMaxWidth().padding(16.dp)) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Text(
                text = stringResource(R.string.notice_switch),
                modifier = Modifier.weight(1f)
            )
            Switch(
                checked = currentEnabled == true,
                enabled = currentEnabled != null,
                onCheckedChange = { checked ->
                    if (!checked) {
                        denied.value = false
                        updateEnabled(false)
                    } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
                        ContextCompat.checkSelfPermission(
                            context,
                            Manifest.permission.POST_NOTIFICATIONS
                        ) != PackageManager.PERMISSION_GRANTED
                    ) {
                        permissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                    } else {
                        denied.value = false
                        updateEnabled(true)
                    }
                }
            )
        }
        Text(
            text = stringResource(R.string.notice_permanent_info),
            style = MaterialTheme.typography.bodySmall,
            modifier = Modifier.padding(top = 8.dp)
        )
        if (NotificationManagerCompat.from(context).areNotificationsEnabled()) {
            Button(
                onClick = {
                    val intent = Intent(Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS).apply {
                        putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName)
                        putExtra(Settings.EXTRA_CHANNEL_ID, Notifier.CHANNEL_WATCH)
                    }
                    context.startActivity(intent)
                },
                modifier = Modifier.padding(top = 8.dp)
            ) {
                Text(text = stringResource(R.string.notice_hide_permanent))
            }
        }
        if (denied.value) {
            Text(
                text = stringResource(R.string.notice_denied),
                color = MaterialTheme.colorScheme.error,
                modifier = Modifier.padding(top = 8.dp)
            )
        }
        if (denied.value || NotificationManagerCompat.from(context).areNotificationsEnabled()) {
            Text(
                text = stringResource(R.string.notice_battery),
                style = MaterialTheme.typography.bodySmall,
                modifier = Modifier.padding(top = 8.dp)
            )
            Button(
                onClick = {
                    val intent = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).apply {
                        data = Uri.fromParts("package", context.packageName, null)
                    }
                    context.startActivity(intent)
                },
                modifier = Modifier.padding(top = 8.dp)
            ) {
                Text(text = stringResource(R.string.notice_settings))
            }
        }
    }
}
