package com.gisa.app.link

import com.gisa.app.protocol.Message
import com.gisa.app.protocol.Received
import com.gisa.app.protocol.Wire
import kotlinx.coroutines.channels.ReceiveChannel
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject
import java.io.IOException
import java.security.SecureRandom

/** Moves packets. `packets` closes when the connection is lost. */
interface Link {
    val packets: ReceiveChannel<ByteArray>
    suspend fun send(packet: ByteArray)
    fun close()
}

class Reply(val type: String, val body: JSONObject)

/** One authenticated conversation with the sub. Requests are answered in order, one at a time. */
class SubClient(private val link: Link, private val key: ByteArray, private val timeoutMs: Long = 6000) {
    private val lock = Mutex()
    private val assembler = Wire.Reassembler()
    private var session = ""
    private var sent = 0
    private var expected = 0

    /** True once the sub has said it is leaving; the link is expected to drop. */
    @Volatile var departed = false
        private set

    suspend fun connect(): JSONObject {
        val nonce = ByteArray(8).also(SecureRandom()::nextBytes).joinToString("") { "%02x".format(it) }
        // The random part proves that the answer is fresh, not a recording.
        val reply = exchange(Message(nonce, 0, "hello", "{}")) {
            it.message.type == "welcome" && it.message.session.length == 32 && it.message.session.endsWith(nonce)
        }
        return reply.body
    }

    suspend fun ask(type: String, body: String = "{}") = exchange(Message(session, sent, type, body)) {
        it.message.session == session && it.message.seq >= expected
    }

    private suspend fun exchange(template: Message, accept: (Received) -> Boolean): Reply = lock.withLock {
        val message = if (template.type == "hello") template else template.copy(seq = sent++)
        for (packet in Wire.chunks(Wire.encode(key, Wire.TO_SUB, message))) link.send(packet)
        withTimeoutOrNull(timeoutMs) {
            while (true) {
                val packet = link.packets.receiveCatching().getOrNull() ?: throw IOException("Connection lost")
                val received = assembler.feed(packet)?.let(Wire::decode) ?: continue
                if (!Wire.verified(key, Wire.TO_APP, received) || !accept(received)) continue
                session = received.message.session
                expected = received.message.seq + 1
                if (received.message.type == "departing") { departed = true; throw IOException("The sub has departed") }
                return@withTimeoutOrNull Reply(received.message.type, JSONObject(received.message.body))
            }
            @Suppress("UNREACHABLE_CODE") null
        } ?: throw IOException("The sub did not answer. Check that this phone is paired with it.")
    }

    fun close() = link.close()
}
