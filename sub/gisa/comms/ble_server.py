"""Bluetooth LE link (BlueZ, through `bless`). See protocol/ble.md."""
import asyncio
import logging
from typing import Callable

from .wire import Reassembler, chunks

log = logging.getLogger(__name__)

SERVICE = "6a1f0001-7b1c-4d53-9c52-6769736130a1"
TO_SUB = "6a1f0002-7b1c-4d53-9c52-6769736130a1"  # app writes here
TO_APP = "6a1f0003-7b1c-4d53-9c52-6769736130a1"  # sub notifies here


class BleLink:
    PACKET = 180  # the app must negotiate an MTU of at least 183

    def __init__(self, name: str, on_message: Callable[[bytes], None], on_close: Callable[[], None]):
        self.name, self._on_message, self._on_close = name, on_message, on_close
        self._server = None
        self._assembler = Reassembler()
        self._connected = False
        self._watch: asyncio.Task | None = None

    async def start(self) -> None:
        if self._server is not None:
            return
        from bless import BlessServer, GATTAttributePermissions, GATTCharacteristicProperties

        server = BlessServer(name=self.name, loop=asyncio.get_running_loop())
        server.write_request_func = self._written
        server.read_request_func = lambda characteristic, **_: characteristic.value or bytearray()
        await server.add_new_service(SERVICE)
        await server.add_new_characteristic(
            SERVICE, TO_SUB, GATTCharacteristicProperties.write, None, GATTAttributePermissions.writeable
        )
        await server.add_new_characteristic(
            SERVICE, TO_APP, GATTCharacteristicProperties.notify, None, GATTAttributePermissions.readable
        )
        await server.start()
        self._server = server
        self._watch = asyncio.create_task(self._watch_connection())

    async def stop(self) -> None:
        server, self._server = self._server, None
        if self._watch:
            self._watch.cancel()
            self._watch = None
        if server:
            await server.stop()
            server.bus.disconnect()
        if self._connected:
            self._connected = False
            self._on_close()

    def send(self, data: bytes) -> bool:
        if self._server is None or not self._connected:
            return False
        characteristic = self._server.get_characteristic(TO_APP)
        for packet in chunks(data, self.PACKET):
            characteristic.value = bytearray(packet)
            if not self._server.update_value(SERVICE, TO_APP):
                return False
        return True

    def _written(self, characteristic, value, **_) -> None:
        if str(characteristic.uuid).lower() != TO_SUB:
            return
        self._connected = True
        message = self._assembler.feed(bytes(value))
        if message is not None:
            self._on_message(message)

    async def _watch_connection(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            if self._connected and not await self._server.is_connected():
                self._connected = False
                self._on_close()
