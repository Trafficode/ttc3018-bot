"""Read and write the raw GRBL byte stream over a local TCP connection."""

import select
import socket
import time


class GrblTcp:
    """Expose the port operations used by the single CNC worker."""

    def __init__(self, host, port):
        connection = socket.create_connection((host, port), timeout=2)
        try:
            connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            connection.settimeout(1)
        except OSError:
            connection.close()
            raise
        self.connection = connection
        self.buffer = bytearray()
        self.received = self.sent = 0
        self.last_rx = self.last_tx = None

    def traffic(self):
        now = time.monotonic()
        return {"rx_bytes":self.received, "tx_bytes":self.sent, "buffered":len(self.buffer),
                "last_rx_s":round(now-self.last_rx, 3) if self.last_rx is not None else None,
                "last_tx_s":round(now-self.last_tx, 3) if self.last_tx is not None else None}

    def _receive(self, timeout):
        ready, _, _ = select.select([self.connection], [], [], timeout)
        if not ready:
            return False
        chunk = self.connection.recv(4096)
        if not chunk:
            raise ConnectionError("Sterownik zamknął połączenie Wi-Fi.")
        self.buffer.extend(chunk)
        self.received += len(chunk)
        self.last_rx = time.monotonic()
        return True

    def _take(self, size):
        data = bytes(self.buffer[:size])
        del self.buffer[:size]
        return data

    @property
    def in_waiting(self):
        if not self.buffer:
            self._receive(0)
        return len(self.buffer)

    def read(self, size):
        return self._take(min(size, self.in_waiting))

    def readline(self, size):
        deadline = time.monotonic() + 0.2
        while True:
            end = self.buffer.find(b"\n", 0, size)
            if end != -1:
                return self._take(end + 1)
            if len(self.buffer) >= size:
                return self._take(size)
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not self._receive(remaining):
                # Keep a partial line for the next read, even across a timeout.
                return b""

    def write(self, data):
        self.connection.sendall(data)
        self.sent += len(data)
        self.last_tx = time.monotonic()
        return len(data)

    def close(self):
        self.connection.close()
