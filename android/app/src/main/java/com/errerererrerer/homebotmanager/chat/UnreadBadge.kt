package com.errerererrerer.homebotmanager.chat

import androidx.compose.material3.Badge
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import com.errerererrerer.homebotmanager.R

internal fun unreadText(count: Int): String? = when {
    count <= 0 -> null
    count <= 99 -> count.toString()
    else -> "99+"
}

@Composable
internal fun UnreadBadge(count: Int, modifier: Modifier = Modifier) {
    val text = unreadText(count) ?: return
    val description = stringResource(R.string.chat_unread, text)
    Badge(
        modifier = modifier.semantics { contentDescription = description }
    ) {
        Text(text = text)
    }
}
