package com.errerererrerer.homebotmanager.http

import com.errerererrerer.homebotmanager.security.FakeSigningKeys
import com.errerererrerer.homebotmanager.security.KeyRole
import com.errerererrerer.homebotmanager.security.RequestSigner
import com.errerererrerer.homebotmanager.security.SigningKeys
import com.errerererrerer.homebotmanager.security.canonicalRequest
import java.security.GeneralSecurityException
import java.security.PrivateKey
import java.security.ProviderException
import java.security.PublicKey
import java.security.Signature
import java.util.Base64
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.runTest
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

private data class SignedRequest(
    val method: String,
    val path: String,
    val headers: Map<String, String>,
    val body: ByteArray
)

private class RecordingTransport : Transport {
    val requests = mutableListOf<SignedRequest>()

    override suspend fun send(
        method: String,
        path: String,
        headers: Map<String, String>,
        body: ByteArray
    ): ApiResult {
        requests += SignedRequest(method, path, headers, body)
        return ApiResult.Success("ok")
    }
}

private class FailingSigningKeys(private val failure: Throwable) : SigningKeys {
    override suspend fun create(role: KeyRole): String = throw failure

    override suspend fun signature(role: KeyRole): Signature? = throw failure

    override suspend fun delete() = Unit
}

private class FailingSignature(private val failure: Throwable) : Signature("SHA256withECDSA") {
    override fun engineInitVerify(publicKey: PublicKey?) { throw failure }

    override fun engineInitSign(privateKey: PrivateKey?) { throw failure }

    override fun engineUpdate(b: Byte) { throw failure }

    override fun engineUpdate(b: ByteArray?, off: Int, len: Int) { throw failure }

    override fun engineSign(): ByteArray = throw failure

    override fun engineVerify(sigBytes: ByteArray?): Boolean = throw failure

    @Deprecated("Required by SignatureSpi")
    override fun engineSetParameter(param: String?, value: Any?) { throw failure }

    @Deprecated("Required by SignatureSpi")
    override fun engineGetParameter(param: String?): Any? = throw failure
}

class SignedClientTest {
    private fun makeClient(
        keys: SigningKeys,
        transport: Transport,
        dispatcher: CoroutineDispatcher
    ) = SignedClient(
        transport,
        RequestSigner("device-id", { 1700000000L }, { "0123456789abcdef" }),
        keys,
        dispatcher
    )

    private fun verifySignature(request: SignedRequest, publicKey: PublicKey) {
        val verifier = Signature.getInstance("SHA256withECDSA")
        verifier.initVerify(publicKey)
        verifier.update(
            canonicalRequest(
                request.method,
                request.path,
                request.headers.getValue("X-HomeBotManager-Time").toLong(),
                request.headers.getValue("X-HomeBotManager-Nonce"),
                request.body
            )
        )
        val signature = Base64.getDecoder().decode(request.headers.getValue("X-HomeBotManager-Signature"))
        assertTrue(verifier.verify(signature))
    }

    @Test
    fun getAndPostUseDeviceKeyAndVerifiableSignatures() = runTest {
        val keys = FakeSigningKeys()
        keys.create(KeyRole.DEVICE)
        val transport = RecordingTransport()
        val client = makeClient(keys, transport, StandardTestDispatcher(testScheduler))

        assertEquals(ApiResult.Success("ok"), client.get("/v1/status?full=1"))
        assertEquals(ApiResult.Success("ok"), client.post("/v1/chat/bot", "{\"x\":1}"))

        assertEquals(2, transport.requests.size)
        val get = transport.requests[0]
        val post = transport.requests[1]
        assertEquals("device", get.headers.getValue("X-HomeBotManager-Key"))
        assertEquals("device", post.headers.getValue("X-HomeBotManager-Key"))
        assertEquals("device-id", get.headers.getValue("X-HomeBotManager-Device"))
        assertEquals("", get.body.decodeToString())
        assertEquals("{\"x\":1}", post.body.decodeToString())
        verifySignature(get, keys.publicKey(KeyRole.DEVICE))
        verifySignature(post, keys.publicKey(KeyRole.DEVICE))
    }

    @Test
    fun postApprovedUsesApprovalKey() = runTest {
        val keys = FakeSigningKeys()
        keys.create(KeyRole.APPROVAL)
        val transport = RecordingTransport()
        val client = makeClient(keys, transport, StandardTestDispatcher(testScheduler))
        val signature = client.approvalSignature()
        assertEquals("SHA256withECDSA", signature?.algorithm)

        val result = client.postApproved("/v1/mode", "{}", requireNotNull(signature))

        assertEquals(ApiResult.Success("ok"), result)
        val request = transport.requests.single()
        assertEquals("approval", request.headers.getValue("X-HomeBotManager-Key"))
        verifySignature(request, keys.publicKey(KeyRole.APPROVAL))
    }

    @Test
    fun missingDeviceKeyReturns401WithoutSending() = runTest {
        val transport = RecordingTransport()
        val client = makeClient(FakeSigningKeys(), transport, StandardTestDispatcher(testScheduler))

        assertEquals(ApiResult.Refused(401, ""), client.get("/v1/status"))
        assertEquals(ApiResult.Refused(401, ""), client.post("/v1/status", "{}"))
        assertEquals(0, transport.requests.size)
    }

    @Test
    fun signingFailuresReturnRefusedWithoutSending() = runTest {
        val failures = listOf(
            ProviderException("provider failure"),
            GeneralSecurityException("security failure")
        )
        failures.forEach { failure ->
            val transport = RecordingTransport()
            val client = makeClient(
                FailingSigningKeys(failure),
                transport,
                StandardTestDispatcher(testScheduler)
            )
            val expected = ApiResult.Refused(0, "signing failed")

            assertEquals(expected, client.get("/v1/status"))
            assertEquals(expected, client.post("/v1/status", "{}"))
            assertEquals(
                expected,
                client.postApproved("/v1/mode", "{}", FailingSignature(failure))
            )
            assertNull(client.approvalSignature())
            assertEquals(0, transport.requests.size)
        }
    }

    @Test
    fun postBytesSignsExactBodyAndSetsBinaryContentType() = runTest {
        val keys = FakeSigningKeys()
        keys.create(KeyRole.DEVICE)
        val transport = RecordingTransport()
        val client = makeClient(keys, transport, StandardTestDispatcher(testScheduler))
        val body = byteArrayOf(0, 1, 2, -1)
        val path = "/v1/files/${"a".repeat(32)}?offset=0"
        assertEquals(ApiResult.Success("ok"), client.postBytes(path, body))
        val request = transport.requests.single()
        assertEquals("application/octet-stream", request.headers.getValue("Content-Type"))
        assertEquals(body.size, request.body.size)
        assertTrue(request.body.contentEquals(body))
        verifySignature(request, keys.publicKey(KeyRole.DEVICE))
    }
    @Test
    fun postBytesKeepsBinaryContentTypeOnWire() = runTest {
        val server = MockWebServer()
        try {
            server.start()
            server.enqueue(MockResponse.Builder().code(200).body("ok").build())
            val keys = FakeSigningKeys()
            keys.create(KeyRole.DEVICE)
            val dispatcher = StandardTestDispatcher(testScheduler)
            val address = server.url("").toString().removeSuffix("/")
            val client = SignedClient(
                ServerClient(ServerAddress(address), dispatcher),
                RequestSigner("device-id", { 1700000000L }, { "0123456789abcdef" }),
                keys,
                dispatcher
            )
            val body = "chunk".toByteArray()
            assertEquals(
                ApiResult.Success("ok"),
                client.postBytes("/v1/files/${"b".repeat(32)}?offset=0", body)
            )
            val request = server.takeRequest()
            assertEquals("application/octet-stream", request.headers.get("Content-Type"))
            assertEquals("chunk", request.body?.utf8())
        } finally {
            server.close()
        }
    }
}
