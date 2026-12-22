package com.gisa.app.link

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.DataInputStream
import java.io.DataOutputStream
import java.net.InetSocketAddress
import java.net.Socket

/** Development only: talks to the simulator without Bluetooth. */
class TcpLink private constructor(private val socket: Socket) : Link {
    override val packets = Channel<ByteArray>(Channel.UNLIMITED)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val output = DataOutputStream(socket.getOutputStream())

    init {
        scope.launch {
            runCatching {
                val input = DataInputStream(socket.getInputStream())
                while (true) packets.trySend(ByteArray(input.readUnsignedShort()).also(input::readFully))
            }
            packets.close()
        }
    }

    override suspend fun send(packet: ByteArray) = withContext(Dispatchers.IO) {
        output.writeShort(packet.size)
        output.write(packet)
        output.flush()
    }

    override fun close() { runCatching { socket.close() }; packets.close(); scope.cancel() }

    companion object {
        suspend fun open(host: String, port: Int): TcpLink = withContext(Dispatchers.IO) {
            val socket = Socket()
            try {
                socket.connect(InetSocketAddress(host, port), 4000)
                TcpLink(socket)
            } catch (e: Exception) { socket.close(); throw e }
        }
    }
}
