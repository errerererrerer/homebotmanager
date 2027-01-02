package com.errerererrerer.roost.setup

import com.errerererrerer.roost.R
import com.errerererrerer.roost.status.chosenRepo
import com.errerererrerer.roost.status.repoPath
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SetupModelsTest {
    private val types = listOf(
        SetupType("coder", single = true),
        SetupType("reviewer", single = true, needs = listOf("coder")),
        SetupType("planner", single = true, needs = listOf("reviewer")),
        SetupType("dailywork")
    )
    private val coder = SetupBot("bot-coder", "coder", "My coder", listOf("bot-reviewer"))

    @Test
    fun theOverviewIsReadAndNewFieldsAreIgnored() {
        val body = """{"available":true,"at":5,"types":[{"type":"coder","single":true,"needs":[]}],""" +
            """"bots":[{"name":"bot-coder","type":"coder","label":"My coder","dependents":[],"new":1}],""" +
            """"archive":[{"id":"bot-x-20270101-120000","name":"bot-x","type":"dailywork","label":"X","at":1,""" +
            """"bytes":2,"hinders":""}],"repos":[{"name":"app","github":"a/app","current":true,"read_only":true,""" +
            """"bots":["bot-coder"],"key":"key-0a1b2c3d","orders":false}],"keys":[{"id":"key-0a1b2c3d",""" +
            """"name":"Mine","repos":["app"],"default":false,"added":1,"check":{"at":1,"state":"ok",""" +
            """"expires":null,"repos":[{"name":"app","read":true,"write":false}],"visible":["a/app"]}}],""" +
            """"requests":[{"id":"1-a","action":"repo_use","what":"app","state":"running","at":1}]}"""
        val setup = requireNotNull(parseSetup(body))
        assertTrue(setup.busy)
        assertTrue(setup.repos.single().readOnly)
        assertEquals(KeyAccess("app", read = true, write = false), setup.keys.single().check?.repos?.single())
        assertEquals("My coder", setup.botLabel("bot-coder"))
        assertEquals(Setup(available = false), parseSetup("""{"available":false}"""))
        assertNull(parseSetup("[]"))
    }

    @Test
    fun aCommandHoldsOnlyItsOwnFields() {
        val repo = SetupRepo("app", "a/app")
        val removed = RemovedBot("bot-x-20270101-120000", "bot-x", "dailywork", "X")
        assertEquals(
            """{"action":"bot_add","type":"dailywork","name":"Travel"}""",
            addBot("dailywork", " Travel ", false).body()
        )
        assertEquals("""{"action":"bot_remove","target":"bot-coder","others":true}""", removeBot(coder).body())
        assertEquals("""{"action":"bot_delete","target":"bot-x-20270101-120000"}""", deleteBot(removed).body())
        assertEquals("""{"action":"repo_add","name":"a/app"}""", addRepo(" a/app", "").body())
        assertEquals(
            """{"action":"repo_set","target":"app","bots":["bot-coder"],"read_only":false}""",
            setRepo(repo, listOf("bot-coder"), false).body()
        )
        assertEquals("""{"action":"repo_key"}""", assignKey("", "").body())
    }

    @Test
    fun aNewBotBringsTheMissingOnes() {
        val empty = Setup(available = true, types = types)
        assertEquals(listOf("coder", "reviewer"), missingTypes(empty, "planner"))
        assertEquals(emptyList<String>(), missingTypes(empty, "dailywork"))
        val withCoder = empty.copy(bots = listOf(coder))
        assertEquals(listOf("reviewer"), missingTypes(withCoder, "planner"))
        assertEquals(listOf("reviewer", "planner", "dailywork"), addableTypes(withCoder).map { it.type })
    }

    @Test
    fun addressesAndNamesAreCheckedBeforeTheFingerprint() {
        listOf("a/b", "https://github.com/some-one/My.App.git", " a/b/ ").forEach { assertTrue(it, isRepoAddress(it)) }
        listOf("", "app", "a/..", "a/b/c", "https://example.com/a/b", "-a/b", "a/b c").forEach {
            assertFalse(it, isRepoAddress(it))
        }
        val key = "ghp_" + "a1B2".repeat(9)
        assertTrue(looksLikeKey("my $key"))
        assertFalse(isName(key))
        assertFalse(isName("  "))
        assertTrue(isName("x".repeat(MAX_NAME_LENGTH)))
        assertFalse(isName("x".repeat(MAX_NAME_LENGTH + 1)))
    }

    @Test
    fun theStateOfAKeyWarnsInTime() {
        val now = 1_800_000_000L
        val day = 86_400L
        fun key(state: String, expires: Long?) = SetupKey("key-0a1b2c3d", "Mine", check = KeyCheck(1, state, expires))
        assertEquals(KeyState.UNCHECKED, keyState(SetupKey("key-0a1b2c3d", "Mine"), now))
        assertEquals(KeyState.WORKS, keyState(key("ok", null), now))
        assertEquals(KeyState.WORKS, keyState(key("ok", now + 15 * day), now))
        assertEquals(KeyState.ENDS_SOON, keyState(key("offline", now + 14 * day), now))
        assertEquals(KeyState.OFFLINE, keyState(key("offline", now + 15 * day), now))
        assertEquals(KeyState.ENDED, keyState(key("ok", now), now))
        assertEquals(KeyState.REFUSED, keyState(key("refused", now + 15 * day), now))
        assertEquals(2L, daysLeft(key("ok", now + 3 * day - 1), now))
        assertEquals(1L, megabytes(0))
        assertEquals(3L, megabytes(2_600_000))
    }

    @Test
    fun progressShowsTheNameThatTheOwnerKnows() {
        val setup = Setup(
            available = true,
            bots = listOf(coder),
            archive = listOf(RemovedBot("bot-x-20270101-120000", "bot-x", "dailywork", "Travel")),
            keys = listOf(SetupKey("key-0a1b2c3d", "Mine"))
        )
        fun label(what: String) = progressLabel(setup, SetupProgress("1", "any", what))
        assertEquals(
            listOf("My coder", "Travel", "Travel", "Mine", "a/app"),
            listOf("bot-coder", "bot-x", "bot-x-20270101-120000", "key-0a1b2c3d", "a/app").map { label(it) }
        )
        assertEquals(R.string.setup_reason_order, reasonText("order"))
        assertNull(reasonText("something new"))
        assertEquals(R.string.setup_reason_off, reasonText("off"))
        assertTrue(hasReason(SetupProgress("1-a", "bot_restore", state = "done", code = "off")))
        assertTrue(hasReason(SetupProgress("1-a", "bot_restore", state = "failed")))
        assertFalse(hasReason(SetupProgress("1-a", "bot_restore", state = "done")))
    }

    @Test
    fun theOrdersOfOneRepositoryHaveTheirOwnAddress() {
        assertEquals("/v1/status", repoPath("/v1/status", null))
        assertEquals("/v1/status?repo=app", repoPath("/v1/status", "app"))
        assertEquals("/v1/status", repoPath("/v1/status", "a&b"))
        assertEquals("/h?before=20270101-120000&repo=app", repoPath("/h", "app", "20270101-120000"))
        assertEquals("app", chosenRepo(listOf("app", "site"), "app"))
        assertNull(chosenRepo(listOf("site"), "app"))
    }
}
