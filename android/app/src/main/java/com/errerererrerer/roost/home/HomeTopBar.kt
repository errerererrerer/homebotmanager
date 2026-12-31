package com.errerererrerer.roost.home

import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.unit.dp
import com.errerererrerer.roost.R

@Composable
internal fun HomeTopBar(
    title: String,
    onOpenSettings: () -> Unit,
    onBack: (() -> Unit)? = null,
    onNewConversation: (() -> Unit)? = null,
    newConversationEnabled: Boolean = false,
    titleStyle: TextStyle = MaterialTheme.typography.headlineSmall,
    modifier: Modifier = Modifier
) {
    Row(
        modifier = modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        if (onBack != null) {
            IconButton(onClick = onBack) {
                Icon(
                    painter = painterResource(R.drawable.ic_back),
                    contentDescription = stringResource(R.string.chat_back_to_chats)
                )
            }
        }
        Text(
            text = title,
            modifier = Modifier.weight(1f),
            style = titleStyle
        )
        if (onNewConversation != null) {
            IconButton(onClick = onNewConversation, enabled = newConversationEnabled) {
                Icon(
                    painter = painterResource(R.drawable.ic_new_conversation),
                    contentDescription = stringResource(R.string.chat_new_conversation)
                )
            }
        }
        IconButton(onClick = onOpenSettings) {
            Icon(
                painter = painterResource(R.drawable.ic_settings),
                contentDescription = stringResource(R.string.settings_open)
            )
        }
    }
}

@Composable
internal fun homeTabTitle(tab: HomeTab): String = when (tab) {
    HomeTab.STATUS -> stringResource(R.string.status_title)
    HomeTab.CHAT -> stringResource(R.string.tab_chat)
    HomeTab.APPROVALS -> stringResource(R.string.approvals_title)
    HomeTab.USAGE -> stringResource(R.string.usage_title)
}
