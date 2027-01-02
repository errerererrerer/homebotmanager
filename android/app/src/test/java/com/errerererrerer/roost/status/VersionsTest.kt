package com.errerererrerer.roost.status

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class VersionsTest {
    private val serverTooOld = VersionProblem(OldPart.SERVER, OLDEST_SERVER)

    @Test
    fun matchingVersionsGiveNoWarning() {
        assertNull(versionProblem(ServerInfo("1.0.0", "1.0.0"), "1.0.0"))
        assertNull(versionProblem(ServerInfo("1.4.2", "1.0.0"), "1.10.0"))
        assertNull(versionProblem(ServerInfo("2.0.0", "1.9.0"), "1.10.0"))
    }

    @Test
    fun newServerAsksForANewerApp() {
        assertEquals(
            VersionProblem(OldPart.APP, "1.10.0"),
            versionProblem(ServerInfo("2.0.0", "1.10.0"), "1.9.3")
        )
    }

    @Test
    fun serverWithoutAVersionIsTooOld() {
        assertEquals(serverTooOld, versionProblem(null, "1.0.0"))
        assertEquals(serverTooOld, versionProblem(null, null))
        assertEquals(serverTooOld, versionProblem(ServerInfo("0.21.0", "0.1.0"), "1.0.0"))
    }

    @Test
    fun unreadableVersionsGiveNoWarning() {
        assertNull(versionProblem(ServerInfo("1.0.0", "1.0.0"), null))
        assertNull(versionProblem(ServerInfo("1.0", "next"), "1.0.0"))
        assertNull(versionProblem(ServerInfo(), "1.0.0"))
    }

    @Test
    fun checkWorksWhenTheRestOfTheAnswerIsUnknown() {
        val body = "{\"server\":{\"version\":\"3.0.0\",\"oldest_app\":\"2.5.0\",\"more\":1},\"bots\":\"changed\"}"

        assertNull(parseStatus(body))
        assertEquals(VersionProblem(OldPart.APP, "2.5.0"), checkVersions(body, "1.0.0"))
    }

    @Test
    fun bodyThatIsNotAStatusGivesNoWarning() {
        assertNull(checkVersions("not json", "1.0.0"))
        assertNull(checkVersions("[]", "1.0.0"))
    }
}
