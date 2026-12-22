package com.gisa.app.protocol

import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.security.MessageDigest
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/** Signed messages and their chunking. Mirrors sub/gisa/comms/wire.py; see protocol/ble.md. */
data class Message(val session: String, val seq: Int, val type: String, val body: String)

class Received(val message: Message, val mac: String)

object Wire {
    const val TO_SUB = "app"
    const val TO_APP = "sub"
    const val PACKET = 180
    const val MAX_MESSAGE = 64 * 1024
    private const val FIRST = 1
    private const val LAST = 2

    private fun hmac(key: ByteArray, text: String): String {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(key, "HmacSHA256"))
        return mac.doFinal(text.toByteArray()).joinToString("") { "%02x".format(it) }
    }

    fun mac(key: ByteArray, direction: String, m: Message) =
        hmac(key, listOf(direction, m.session, m.seq.toString(), m.type, m.body).joinToString("\n"))

    /** Secrets both sides can compute, so they are never sent over the air. */
    fun derive(key: ByteArray, purpose: String) = hmac(key, "derive:$purpose").take(32)

    fun encode(key: ByteArray, direction: String, m: Message): ByteArray = JSONObject()
        .put("session", m.session).put("seq", m.seq).put("type", m.type).put("body", m.body)
        .put("mac", mac(key, direction, m)).toString().toByteArray()

    /** Checks structure only; null if malformed. */
    fun decode(data: ByteArray): Received? = runCatching {
        val o = JSONObject(String(data, Charsets.UTF_8))
        check(o.length() == 5)
        fun text(name: String) = o.get(name) as String
        Received(Message(text("session"), o.get("seq") as Int, text("type"), text("body")), text("mac"))
    }.getOrNull()

    fun verified(key: ByteArray, direction: String, r: Received) =
        MessageDigest.isEqual(mac(key, direction, r.message).toByteArray(), r.mac.toByteArray())

    fun chunks(data: ByteArray, size: Int = PACKET): List<ByteArray> {
        val room = size - 2
        val count = maxOf(1, (data.size + room - 1) / room)
        return List(count) { i ->
            val flags = (if (i == 0) FIRST else 0) or (if (i == count - 1) LAST else 0)
            byteArrayOf(flags.toByte(), i.toByte()) + data.copyOfRange(i * room, minOf(data.size, (i + 1) * room))
        }
    }

    class Reassembler {
        private var buffer: ByteArrayOutputStream? = null
        private var next = 0

        /** Returns a complete message, or null. Anything out of order drops the message. */
        fun feed(packet: ByteArray): ByteArray? {
            if (packet.size < 2) return drop()
            val flags = packet[0].toInt()
            if (flags and FIRST != 0) { buffer = ByteArrayOutputStream(); next = 0 }
            val b = buffer ?: return null
            if (packet[1] != next.toByte()) return drop()
            b.write(packet, 2, packet.size - 2)
            next++
            if (b.size() > MAX_MESSAGE) return drop()
            if (flags and LAST == 0) return null
            buffer = null
            return b.toByteArray()
        }

        private fun drop(): ByteArray? { buffer = null; return null }
    }
}
