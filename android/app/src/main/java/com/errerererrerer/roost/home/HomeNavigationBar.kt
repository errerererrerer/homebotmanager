package com.errerererrerer.roost.home

import androidx.compose.material3.BadgedBox
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import com.errerererrerer.roost.R
import com.errerererrerer.roost.chat.UnreadBadge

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
    val itemColors = NavigationBarItemDefaults.colors(
        selectedIconColor = MaterialTheme.colorScheme.onSurface,
        selectedTextColor = MaterialTheme.colorScheme.onSurface,
        indicatorColor = MaterialTheme.colorScheme.surfaceVariant,
        unselectedIconColor = MaterialTheme.colorScheme.onSurfaceVariant,
        unselectedTextColor = MaterialTheme.colorScheme.onSurfaceVariant
    )
    NavigationBar(
        containerColor = MaterialTheme.colorScheme.background
    ) {
        NavigationBarItem(
            selected = selected == HomeTab.STATUS,
            onClick = { onSelect(HomeTab.STATUS) },
            colors = itemColors,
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
            colors = itemColors,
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
                colors = itemColors,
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
            colors = itemColors,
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
