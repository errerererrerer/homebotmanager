package com.errerererrerer.homebotmanager.http

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ServerAddressTest {
    @Test
    fun acceptsTailscaleAddresses() {
        assertEquals(
            ServerAddress("https://pc.tail1.ts.net"),
            parseServerAddress(" PC.tail1.ts.net/ ")
        )
        assertEquals(
            ServerAddress("http://pc.tail1.ts.net:8650"),
            parseServerAddress("http://pc.tail1.ts.net:8650")
        )
    }

    @Test
    fun normalizesAddressText() {
        val expected = ServerAddress("http://pc-a.tail1.ts.net:8650")
        val valid = listOf(
            "http:// pc-a.tail1.ts.net:8650",
            "http://pc-a. tail1.ts.net:8650",
            "http://pc-a.tail1.ts.net:8650\n",
            "\u200Bhttp://pc-a.tail1.ts.net:8650",
            "http://pc-a.tail1.ts.net:8650\u200B",
            "\uFEFFhttp://pc-a.tail1.ts.net:8650",
            "\u00A0http://pc-a.tail1.ts.net:8650\u00A0",
            "http://pc\u2011a.tail1.ts.net:8650",
            "http://pc\u2212a.tail1.ts.net:8650",
            "HTTP://PC-A.tail1.ts.net:8650/",
            "http://pc-a.tail1.ts.net.:8650"
        )

        valid.forEach { text ->
            assertEquals(expected, parseServerAddress(text))
        }
    }

    @Test
    fun rejectsInvalidAddresses() {
        val invalid = listOf(
            "",
            "pc",
            "https://evil.com",
            "https://ts.net",
            "https://pc.ts.net.evil.com",
            "https://a@pc.t.ts.net",
            "https://pc.t.ts.net/x",
            "ftp://pc.t.ts.net",
            "pc.t.ts.net:0",
            "pc.t.ts.net:70000",
            "192.168.0.1",
            "https://pc.t.ts.net?full=1",
            "https://pc.t.ts.net#fragment",
            "https://pc..ts.net",
            "https://pc.t.ts.net:",
            "http://100.64.0.1:8650",
            "http://pc-a:8650",
            "http//pc-a.tail1.ts.net",
            "http://http://pc-a.tail1.ts.net",
            "http://pc-a.tail1.ts.net.evil.com",
            "http://pc\u212A.tail1.ts.net",
            "http://pc\u017F.tail1.ts.net"
        )

        invalid.forEach { text ->
            assertNull(text, parseServerAddress(text))
        }
    }
}
