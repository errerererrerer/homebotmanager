package com.errerererrerer.roost

import android.content.Context
import com.errerererrerer.roost.chat.ChatStore
import com.errerererrerer.roost.chat.DiskOutgoingFiles
import com.errerererrerer.roost.chat.OutgoingFiles
import com.errerererrerer.roost.chat.PreferencesChatStore
import com.errerererrerer.roost.http.ServerClient
import com.errerererrerer.roost.http.SignedClient
import com.errerererrerer.roost.language.LanguageManager
import com.errerererrerer.roost.language.PreferencesLanguageStore
import com.errerererrerer.roost.notices.NoticeStore
import com.errerererrerer.roost.notices.NoticeTarget
import com.errerererrerer.roost.notices.PreferencesNoticeStore
import com.errerererrerer.roost.pairing.Pairing
import com.errerererrerer.roost.pairing.PairingService
import com.errerererrerer.roost.pairing.PreferencesPairingStore
import com.errerererrerer.roost.security.KeystoreSigningKeys
import com.errerererrerer.roost.security.RequestSigner
import com.errerererrerer.roost.security.newNonce
import com.errerererrerer.roost.status.BotListStore
import com.errerererrerer.roost.status.PreferencesBotListStore
import com.errerererrerer.roost.theme.AppearanceManager
import com.errerererrerer.roost.theme.PreferencesAppearanceStore
import java.io.File
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow

class AppContainer(context: Context) {
    private val dispatcher = Dispatchers.IO
    private val keys = KeystoreSigningKeys(dispatcher)
    private val store = PreferencesPairingStore(context.applicationContext, dispatcher)

    val languageManager = LanguageManager(
        PreferencesLanguageStore(context.applicationContext, dispatcher)
    )

    val appearanceManager = AppearanceManager(
        PreferencesAppearanceStore(context.applicationContext, dispatcher)
    )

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

    /** The repository whose plan and history are shown; null means all. */
    val planRepo: MutableStateFlow<String?> = MutableStateFlow(null)

    suspend fun unpair() {
        planRepo.value = null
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
