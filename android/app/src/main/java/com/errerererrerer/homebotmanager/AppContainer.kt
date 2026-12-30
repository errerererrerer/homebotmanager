package com.errerererrerer.homebotmanager

import android.content.Context
import com.errerererrerer.homebotmanager.chat.ChatStore
import com.errerererrerer.homebotmanager.chat.DiskOutgoingFiles
import com.errerererrerer.homebotmanager.chat.OutgoingFiles
import com.errerererrerer.homebotmanager.chat.PreferencesChatStore
import com.errerererrerer.homebotmanager.http.ServerClient
import com.errerererrerer.homebotmanager.http.SignedClient
import com.errerererrerer.homebotmanager.notices.NoticeStore
import com.errerererrerer.homebotmanager.notices.NoticeTarget
import com.errerererrerer.homebotmanager.notices.PreferencesNoticeStore
import com.errerererrerer.homebotmanager.pairing.Pairing
import com.errerererrerer.homebotmanager.pairing.PairingService
import com.errerererrerer.homebotmanager.pairing.PreferencesPairingStore
import com.errerererrerer.homebotmanager.security.KeystoreSigningKeys
import com.errerererrerer.homebotmanager.security.RequestSigner
import com.errerererrerer.homebotmanager.security.newNonce
import com.errerererrerer.homebotmanager.status.BotListStore
import com.errerererrerer.homebotmanager.status.PreferencesBotListStore
import java.io.File
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow

class AppContainer(context: Context) {
    private val dispatcher = Dispatchers.IO
    private val keys = KeystoreSigningKeys(dispatcher)
    private val store = PreferencesPairingStore(context.applicationContext, dispatcher)

    val pairingService = PairingService(keys, store) { address ->
        ServerClient(address, dispatcher)
    }

    val chatStore: ChatStore = PreferencesChatStore(context.applicationContext, dispatcher)
    val botListStore: BotListStore = PreferencesBotListStore(context.applicationContext, dispatcher)
    val noticeStore: NoticeStore = PreferencesNoticeStore(context.applicationContext, dispatcher)
    val outgoingFiles: OutgoingFiles = DiskOutgoingFiles(
        File(context.applicationContext.filesDir, "outgoing"),
        dispatcher,
        { newNonce() },
        { System.currentTimeMillis() }
    )
    val appVisible: MutableStateFlow<Boolean> = MutableStateFlow(false)
    val noticeTarget: MutableStateFlow<NoticeTarget?> = MutableStateFlow(null)

    suspend fun unpair() {
        try {
            chatStore.clear()
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // Conversation cleanup failures must not prevent phone unpairing.
        }
        try {
            botListStore.clear()
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // Bot-list cleanup failures must not prevent phone unpairing.
        }
        try {
            noticeStore.clear()
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // Notice cleanup failures must not prevent phone unpairing.
        }
        try {
            outgoingFiles.clear()
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // Outgoing-file cleanup failures must not prevent phone unpairing.
        }
        pairingService.unpair()
    }

    fun signedClient(pairing: Pairing, readTimeoutMillis: Int = 30_000): SignedClient = SignedClient(
        ServerClient(pairing.address, dispatcher, readTimeoutMillis),
        RequestSigner(
            pairing.deviceId,
            { System.currentTimeMillis() / 1000 },
            { newNonce() }
        ),
        keys,
        dispatcher
    )
}
