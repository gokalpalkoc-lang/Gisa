package com.gisa.app

import com.gisa.app.link.Link
import com.gisa.app.link.SubClient
import com.gisa.app.protocol.Message
import com.gisa.app.protocol.Pairing
import com.gisa.app.protocol.Wire
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.test.runTest
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.io.IOException

private val vectors = JSONObject(File(System.getProperty("vectors")!!).readText())
private fun hex(s: String) = s.chunked(2).map { it.toInt(16).toByte() }.toByteArray()
private fun ByteArray.hex() = joinToString("") { "%02x".format(it) }
private val key = hex(vectors.getString("key"))
private fun JSONArray.objects() = List(length(), ::getJSONObject)

class ProtocolTest {
    private fun accepted(v: JSONObject) = Wire.decode(v.getString("text").toByteArray())
        ?.let { Wire.verified(key, v.getString("direction"), it) } ?: false

    @Test fun acceptsWhatTheSubAccepts() = vectors.getJSONArray("valid").objects().forEach { assertTrue(accepted(it)) }

    @Test fun rejectsWhatTheSubRejects() =
        vectors.getJSONArray("invalid").objects().forEach { assertFalse(it.getString("why"), accepted(it)) }

    @Test fun derivesTheSameSecrets() = vectors.getJSONObject("derived").let { d ->
        d.keys().forEach { assertEquals(d.getString(it), Wire.derive(key, it)) }
    }

    @Test fun chunksMatch() {
        val c = vectors.getJSONObject("chunks")
        val packets = Wire.chunks(hex(c.getString("message")), c.getInt("size"))
        assertEquals(c.getJSONArray("packets").let { a -> List(a.length(), a::getString) }, packets.map { it.hex() })
        val r = Wire.Reassembler()
        assertNull(r.feed(packets[0])); assertNull(r.feed(packets[2])) // one lost
        assertEquals(c.getString("message"), packets.map(r::feed).last()!!.hex())
    }

    @Test fun pairingCode() {
        assertEquals("gisa-01", Pairing.parse(" gisa1:gisa-01:${key.hex()}\n")!!.name)
        listOf("", "gisa1:x:12", "gisa2:x:${key.hex()}", "gisa1:x:${key.hex()}0").forEach { assertNull(Pairing.parse(it)) }
    }
}

/** Answers like the sub, or like something pretending to be it. */
private class FakeSub(private val signingKey: ByteArray, private val answer: (Message) -> List<Message>) : Link {
    override val packets = Channel<ByteArray>(Channel.UNLIMITED)
    private val assembler = Wire.Reassembler()
    override suspend fun send(packet: ByteArray) {
        val m = assembler.feed(packet)?.let(Wire::decode)?.message ?: return
        answer(m).forEach { r -> Wire.chunks(Wire.encode(signingKey, Wire.TO_APP, r)).forEach { packets.send(it) } }
    }
    override fun close() { packets.close() }
}

private val random = "0123456789abcdef"

class SubClientTest {
    private fun welcome(m: Message) = Message(random + m.session, 0, "welcome", "{}")

    @Test fun ignoresRepeatedAnswers() = runTest {
        val sub = FakeSub(key) { m ->
            if (m.type == "hello") listOf(welcome(m))
            else listOf(Message(m.session, 0, "status", """{"old":true}"""), Message(m.session, 1, "status", "{}"))
        }
        val c = SubClient(sub, key)
        c.connect()
        assertFalse(c.ask("status").body.has("old"))
    }

    @Test fun refusesAnImpostor() {
        val wrongKey = FakeSub(ByteArray(32)) { listOf(welcome(it)) }
        val recording = FakeSub(key) { listOf(Message(random + random, 0, "welcome", "{}")) }
        for (sub in listOf(wrongKey, recording))
            assertThrows(IOException::class.java) { runTest { SubClient(sub, key).connect() } }
    }

    @Test fun noticesDeparture() {
        val sub = FakeSub(key) { m -> listOf(if (m.type == "hello") welcome(m) else Message(m.session, 1, "departing", "{}")) }
        val c = SubClient(sub, key)
        assertThrows(IOException::class.java) { runTest { c.connect(); c.ask("status") } }
        assertTrue(c.departed)
    }
}
