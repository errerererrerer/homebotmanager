package com.errerererrerer.homebotmanager.home

import androidx.compose.material3.BadgedBox
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import com.errerererrerer.homebotmanager.R
import com.errerererrerer.homebotmanager.chat.UnreadBadge

internal enum class HomeTab {
    STATUS,
    CHAT,
    APPROVALS,
    USAGE
}

@Composable
internal fun HomeNavigationBar(
    selected: HomeTab,
    approvalsEnabled: Boolean,
    totalUnread: Int,
    onSelect: (HomeTab) -> Unit
) {
    NavigationBar {
        NavigationBarItem(
            selected = selected == HomeTab.STATUS,
            onClick = { onSelect(HomeTab.STATUS) },
            icon = {
                Icon(
                    painter = painterResource(R.drawable.ic_tab_status),
                    contentDescription = null
                )
            },
            label = { Text(text = stringResource(R.string.tab_status)) }
        )
        NavigationBarItem(
            selected = selected == HomeTab.CHAT,
            onClick = { onSelect(HomeTab.CHAT) },
            icon = {
                BadgedBox(badge = { UnreadBadge(count = totalUnread) }) {
                    Icon(
                        painter = painterResource(R.drawable.ic_tab_chat),
                        contentDescription = null
                    )
                }
            },
            label = { Text(text = stringResource(R.string.tab_chat)) }
        )
        if (approvalsEnabled) {
            NavigationBarItem(
                selected = selected == HomeTab.APPROVALS,
                onClick = { onSelect(HomeTab.APPROVALS) },
                icon = {
                    Icon(
                        painter = painterResource(R.drawable.ic_tab_approvals),
                        contentDescription = null
                    )
                },
                label = { Text(text = stringResource(R.string.tab_approvals)) }
            )
        }
        NavigationBarItem(
            selected = selected == HomeTab.USAGE,
            onClick = { onSelect(HomeTab.USAGE) },
            icon = {
                Icon(
                    painter = painterResource(R.drawable.ic_tab_usage),
                    contentDescription = null
                )
            },
            label = { Text(text = stringResource(R.string.tab_usage)) }
        )
    }
}
