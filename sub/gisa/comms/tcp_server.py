"""Development stand-in for Bluetooth: the same packets, each prefixed by a 2-byte length."""
import asyncio
import struct
from typing import Callable

from .wire import Reassembler, chunks


class TcpLink:
    PACKET = 180  # like a typical Bluetooth packet

    def __init__(self, host: str, port: int, on_message: Callable[[bytes], None], on_close: Callable[[], None]):
        self.host, self.port, self._on_message, self._on_close = host, port, on_message, on_close
        self._server: asyncio.Server | None = None
        self._writer: asyncio.StreamWriter | None = None

    async def start(self) -> None:
        if self._server is None:
            self._server = await asyncio.start_server(self._client, self.host, self.port)
            self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            self._server = None
        if self._writer:
            self._writer.close()

    def send(self, data: bytes) -> bool:
        if self._writer is None or self._writer.is_closing():
            return False
        for packet in chunks(data, self.PACKET):
            self._writer.write(struct.pack(">H", len(packet)) + packet)
        return True

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._writer:
            writer.close()  # one phone at a time
            return
        self._writer, assembler = writer, Reassembler()
        try:
            while True:
                (size,) = struct.unpack(">H", await reader.readexactly(2))
                message = assembler.feed(await reader.readexactly(size))
                if message is not None:
                    self._on_message(message)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self._writer = None
            writer.close()
            self._on_close()
