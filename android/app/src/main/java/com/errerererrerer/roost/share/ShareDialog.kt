package com.errerererrerer.roost.share

import android.content.Intent
import android.net.Uri
import android.os.BadParcelableException
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.core.content.IntentCompat
import androidx.lifecycle.ViewModel
import com.errerererrerer.roost.AppContainer
import com.errerererrerer.roost.R
import com.errerererrerer.roost.chat.ContentFileSource
import com.errerererrerer.roost.chat.chatViewModel
import com.errerererrerer.roost.notices.NoticeTarget
import com.errerererrerer.roost.pairing.Pairing
import com.errerererrerer.roost.status.BotEntry
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow

data class SharedContent(
    val uris: List<Uri>,
    val text: String
)

class ShareViewModel : ViewModel() {
    val content: MutableStateFlow<SharedContent?> = MutableStateFlow(null)
}

internal fun sharedContentFromIntent(intent: Intent?): SharedContent? {
    if (intent == null ||
        (intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0 ||
        (intent.action != Intent.ACTION_SEND && intent.action != Intent.ACTION_SEND_MULTIPLE)
    ) {
        return null
    }
    return try {
        val text = intent.getStringExtra(Intent.EXTRA_TEXT).orEmpty()
        val uris = if (intent.action == Intent.ACTION_SEND_MULTIPLE) {
            IntentCompat.getParcelableArrayListExtra(
                intent,
                Intent.EXTRA_STREAM,
                Uri::class.java
            ).orEmpty()
        } else {
            listOfNotNull(
                IntentCompat.getParcelableExtra(
                    intent,
                    Intent.EXTRA_STREAM,
                    Uri::class.java
                )
            )
        }
        val accepted = uris.filter { isShareable(it.scheme) }.take(6)
        if (accepted.isEmpty() && text.isEmpty()) null else SharedContent(accepted, text)
    } catch (_: BadParcelableException) {
        null
    }
}

fun isShareable(scheme: String?): Boolean = scheme.equals("content", ignoreCase = true)

fun joinDraft(draft: String, shared: String): String = when {
    shared.isEmpty() -> draft
    draft.isEmpty() -> shared
    else -> "$draft\n$shared"
}

@Composable
fun ShareDialog(
    pairing: Pairing,
    container: AppContainer,
    content: SharedContent,
    onDone: () -> Unit
) {
    AlertDialog(
        onDismissRequest = onDone,
        title = { Text(text = stringResource(R.string.share_title)) },
        text = {
            ShareBotList(
                pairing = pairing,
                container = container,
                content = content,
                onDone = onDone
            )
        },
        confirmButton = {
            TextButton(onClick = onDone) {
                Text(text = stringResource(R.string.cancel))
            }
        }
    )
}

@Composable
private fun ShareBotList(
    pairing: Pairing,
    container: AppContainer,
    content: SharedContent,
    onDone: () -> Unit
) {
    val bots = remember { mutableStateOf<List<BotEntry>>(emptyList()) }
    LaunchedEffect(container.botListStore) {
        try {
            bots.value = container.botListStore.load()
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // Keep the dialog usable when the saved bot list cannot be read.
            bots.value = emptyList()
        }
    }
    Column(modifier = Modifier.verticalScroll(rememberScrollState())) {
        Text(text = stringResource(R.string.share_choose_bot))
        if (bots.value.isEmpty()) {
            Text(text = stringResource(R.string.chat_no_bots))
        } else {
            bots.value.forEach { bot ->
                ShareBotButton(
                    pairing = pairing,
                    container = container,
                    bot = bot,
                    content = content,
                    onDone = onDone
                )
            }
        }
    }
}

@Composable
private fun ShareBotButton(
    pairing: Pairing,
    container: AppContainer,
    bot: BotEntry,
    content: SharedContent,
    onDone: () -> Unit
) {
    val context = LocalContext.current
    val chat = chatViewModel(pairing, bot.name, container)
    TextButton(
        onClick = {
            // setDraft clears errors, so addFiles must report file errors afterwards.
            chat.setDraft(joinDraft(chat.state.value.draft, content.text))
            chat.addFiles(
                content.uris.map { ContentFileSource(context.contentResolver, it) }
            )
            container.noticeTarget.value = NoticeTarget.Chat(bot.name)
            onDone()
        },
        modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)
    ) {
        Text(text = bot.label.ifEmpty { bot.name })
    }
}
