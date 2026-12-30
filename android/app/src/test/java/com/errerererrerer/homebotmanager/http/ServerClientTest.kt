package com.errerererrerer.homebotmanager.http

import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.runTest
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test

class ServerClientTest {
    private val server = MockWebServer()

    @Before
    fun startServer() {
        server.start()
    }

    @After
    fun stopServer() {
        server.close()
    }

    private fun response(code: Int, body: String = ""): MockResponse =
        MockResponse.Builder().code(code).body(body).build()

    private fun client(dispatcher: CoroutineDispatcher): ServerClient {
        val baseUrl = server.url("").toString().removeSuffix("/")
        return ServerClient(ServerAddress(baseUrl), dispatcher)
    }

    @Test
    fun getReturnsSuccessAndForwardsRequest() = runTest {
        server.enqueue(response(200, "OK"))

        val result = client(StandardTestDispatcher(testScheduler)).send(
            "GET",
            "/v1/status?full=1",
            mapOf("X-Test" to "value"),
            ByteArray(0)
        )

        assertEquals(ApiResult.Success("OK"), result)
        val request = server.takeRequest()
        assertEquals("GET", request.method)
        assertEquals("/v1/status?full=1", request.target)
        assertEquals("value", request.headers.get("X-Test"))
    }

    @Test
    fun postSendsJsonBodyAndContentType() = runTest {
        server.enqueue(response(200, "created"))
        val body = "{\"code\":\"1234\"}".toByteArray(Charsets.UTF_8)

        val result = client(StandardTestDispatcher(testScheduler)).send(
            "POST",
            "/v1/pair",
            emptyMap(),
            body
        )

        assertEquals(ApiResult.Success("created"), result)
        val request = server.takeRequest()
        assertEquals("POST", request.method)
        assertEquals("/v1/pair", request.target)
        assertEquals("application/json", request.headers.get("Content-Type"))
        assertEquals(body.size.toString(), request.headers.get("Content-Length"))
        assertEquals(body.decodeToString(), request.body?.utf8())
    }

    @Test
    fun jsonErrorDetailIsReturned() = runTest {
        server.enqueue(response(409, "{\"detail\":\"already paired\"}"))

        val result = client(StandardTestDispatcher(testScheduler)).send(
            "GET", "/v1/pair", emptyMap(), ByteArray(0)
        )

        assertEquals(ApiResult.Refused(409, "already paired"), result)
    }

    @Test
    fun nonJsonErrorHasEmptyDetail() = runTest {
        server.enqueue(response(500, "server error"))

        val result = client(StandardTestDispatcher(testScheduler)).send(
            "GET", "/v1/status", emptyMap(), ByteArray(0)
        )

        assertEquals(ApiResult.Refused(500, ""), result)
    }

    @Test
    fun redirectIsRefusedWithoutFollowing() = runTest {
        val redirect = MockResponse.Builder()
            .code(302)
            .addHeader("Location", server.url("/next").toString())
            .build()
        server.enqueue(redirect)

        val result = client(StandardTestDispatcher(testScheduler)).send(
            "GET", "/v1/status", emptyMap(), ByteArray(0)
        )

        assertEquals(ApiResult.Refused(302, ""), result)
        assertEquals(1, server.requestCount)
    }

    @Test
    fun closedServerIsOffline() = runTest {
        val baseUrl = server.url("").toString().removeSuffix("/")
        server.close()

        val result = ServerClient(
            ServerAddress(baseUrl),
            StandardTestDispatcher(testScheduler)
        ).send("GET", "/v1/status", emptyMap(), ByteArray(0))

        assertEquals(ApiResult.Offline, result)
    }
}
