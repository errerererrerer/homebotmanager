package com.errerererrerer.roost.chat

import android.content.ContentResolver
import android.net.Uri
import android.provider.OpenableColumns
import android.text.format.Formatter
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.size
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.errerererrerer.roost.R
import java.io.IOException
import java.io.InputStream

private fun <T> contentCall(block: () -> T): T = try {
    block()
} catch (e: IllegalArgumentException) {
    throw IOException(e)
} catch (e: IllegalStateException) {
    throw IOException(e)
} catch (e: UnsupportedOperationException) {
    throw IOException(e)
}

class ContentFileSource(
    private val resolver: ContentResolver,
    private val uri: Uri
) : FileSource {
    override fun name(): String = contentCall {
        resolver.query(
            uri,
            arrayOf(OpenableColumns.DISPLAY_NAME),
            null,
            null,
            null
        )?.use { cursor ->
            if (!cursor.moveToFirst()) {
                ""
            } else {
                val column = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                if (column >= 0) cursor.getString(column).orEmpty() else ""
            }
        } ?: ""
    }

    override fun open(): InputStream? = contentCall { resolver.openInputStream(uri) }
}

private val photoExtensions = setOf("jpg", "jpeg", "png", "webp", "gif", "heic", "bmp")

fun isPhoto(name: String): Boolean =
    name.substringAfterLast('.', "").lowercase() in photoExtensions

@Composable
internal fun AttachFilesButton(onAddFiles: (List<FileSource>) -> Unit) {
    val context = LocalContext.current
    val launcher = rememberLauncherForActivityResult(
        ActivityResultContracts.GetMultipleContents()
    ) { uris ->
        if (uris.isNotEmpty()) {
            onAddFiles(uris.map { ContentFileSource(context.contentResolver, it) })
        }
    }
    IconButton(
        onClick = { launcher.launch("*/*") },
        modifier = Modifier.size(48.dp)
    ) {
        Icon(
            painter = painterResource(R.drawable.ic_attach),
            contentDescription = stringResource(R.string.chat_attach_files)
        )
    }
}

@Composable
internal fun DraftFiles(
    files: List<ChatFile>,
    adding: Boolean,
    photos: Boolean?,
    onRemove: (String) -> Unit
) {
    val context = LocalContext.current
    Column(
        modifier = Modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(4.dp)
    ) {
        files.forEach { file ->
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = file.name,
                        softWrap = true
                    )
                    Text(
                        text = Formatter.formatShortFileSize(context, file.size),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
                val removeDescription = stringResource(R.string.chat_remove_file, file.name)
                TextButton(
                    onClick = { onRemove(file.id) },
                    modifier = Modifier
                        .defaultMinSize(minWidth = 48.dp, minHeight = 48.dp)
                        .semantics {
                            contentDescription = removeDescription
                        }
                ) {
                    Text(
                        text = stringResource(R.string.chat_remove_queued),
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
            }
        }
        if (adding) {
            CircularProgressIndicator(modifier = Modifier.size(20.dp))
        }
        if (photos == false && files.any { isPhoto(it.name) }) {
            Text(
                text = stringResource(R.string.chat_photo_warning),
                style = MaterialTheme.typography.bodySmall
            )
        }
    }
}

@Composable
internal fun MessageFileNames(files: List<ChatFile>) {
    if (files.isNotEmpty()) {
        Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
            files.forEach { file ->
                Text(
                    text = file.name,
                    softWrap = true,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
        }
    }
}
