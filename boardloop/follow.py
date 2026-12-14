"""Live COM capture. The agent pulls new lines; the cockpit is only a check."""

from __future__ import annotations

import os
import re
import select
import threading
import time

from boardloop.config import ConfigError

_PORT = re.compile(
    r"^(COM\d{1,3}"
    r"|/dev/tty(?:ACM|USB|S|AMA)\d+"
    r"|/dev/(?:tty|cu)\.[A-Za-z0-9._-]+"
    r"|/dev/pts/\d+)$"
)
_LINE_CAP = 500
_RING = 2000

try:
    import termios
except ImportError:
    termios = None  # type: ignore[assignment]


def check_port(port: str) -> str:
    text = str(port or "").strip()
    if not _PORT.match(text):
        raise ConfigError("串口只能是 COMx、/dev/ttyACM*、/dev/ttyUSB* 或 /dev/pts/*")
    return text


class SerialFollow:
    """Background reader. `read` returns only the lines the agent has not taken."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._lines: list[tuple[int, str]] = []
        self._seq = 0
        self._delivered = 0
        self._event = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.port = ""
        self.baud = 115200
        self.error = ""
        self.opened = False

    def start(self, port: str, baud: int) -> None:
        port = check_port(port)
        baud = int(baud)
        if baud < 300 or baud > 2_000_000:
            raise ConfigError("波特率超出范围")
        self.close()
        self._stop.clear()
        with self._lock:
            self._lines.clear()
            self._seq = 0
            self._delivered = 0
            self.error = ""
            self.port = port
            self.baud = baud
            self.opened = True
        self._thread = threading.Thread(target=self._run, name="boardloop-com", daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 0.25
        while time.monotonic() < deadline:
            if self.error or not self.opened:
                break
            if self._thread is not None and not self._thread.is_alive() and not self.opened:
                break
            time.sleep(0.05)
        if self.error:
            self.opened = False
            raise ConfigError(self.error)

    def read(self, cursor: int | None, wait_ms: int, max_lines: int) -> dict:
        wait_ms = max(0, min(int(wait_ms), 4000))
        max_lines = max(1, min(int(max_lines), 40))
        if cursor is None:
            cursor = self._delivered
        cursor = max(0, int(cursor))
        deadline = time.monotonic() + (wait_ms / 1000)
        while True:
            fresh = self._since(cursor)
            if fresh or wait_ms == 0 or time.monotonic() >= deadline or not self.opened:
                break
            self._event.wait(timeout=max(0.0, min(0.2, deadline - time.monotonic())))
            self._event.clear()
        chunk = fresh[:max_lines]
        dropped = False
        with self._lock:
            if self._lines and cursor < self._lines[0][0] - 1:
                dropped = True
        next_cursor = chunk[-1][0] if chunk else cursor
        self._delivered = next_cursor
        return {
            "cursor": next_cursor,
            "lines": [line for _, line in chunk],
            "open": self.opened,
            "port": self.port,
            "baud": self.baud,
            "error": self.error,
            "dropped": dropped,
        }

    def close(self) -> None:
        self._stop.set()
        self.opened = False
        self._event.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.5)
        self._thread = None

    def _since(self, cursor: int) -> list[tuple[int, str]]:
        with self._lock:
            return [(seq, line) for seq, line in self._lines if seq > cursor]

    def _push(self, line: str) -> None:
        text = line.rstrip("\r\n")
        if not text.strip():
            return
        if len(text) > _LINE_CAP:
            text = text[:_LINE_CAP] + "…"
        with self._lock:
            self._seq += 1
            self._lines.append((self._seq, text))
            if len(self._lines) > _RING:
                self._lines = self._lines[-_RING:]
        self._event.set()

    def _fail(self, message: str) -> None:
        self.error = message
        self.opened = False
        self._event.set()

    def _run(self) -> None:
        try:
            if os.name == "nt":
                self._run_pyserial()
            else:
                self._run_posix()
        except Exception as exc:
            self._fail(str(exc))
        else:
            self.opened = False
            self._event.set()

    def _run_posix(self) -> None:
        from boardloop.engine import _baud_flag, _raw_termios

        if termios is None:
            self._fail("这个系统没有 termios，读串口需要 pip install pyserial")
            return
        flag = _baud_flag(self.baud)
        if flag is None:
            self._fail(f"不支持的波特率 {self.baud}")
            return
        try:
            fd = os.open(self.port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        except OSError as exc:
            self._fail(f"打不开 {self.port}: {exc.strerror or exc}")
            return
        pending = ""
        try:
            _raw_termios(fd, flag)
            while not self._stop.is_set():
                ready, _, _ = select.select([fd], [], [], 0.2)
                if not ready:
                    continue
                try:
                    chunk = os.read(fd, 4096)
                except BlockingIOError:
                    continue
                if not chunk:
                    continue
                pending = self._consume(pending, chunk.decode("utf-8", errors="replace"))
        finally:
            os.close(fd)
            if pending.strip():
                self._push(pending)

    def _run_pyserial(self) -> None:
        try:
            import serial
        except ImportError:
            self._fail("Windows 上读串口需要 pip install pyserial")
            return
        pending = ""
        try:
            handle = serial.Serial(self.port, self.baud, timeout=0.2)
        except Exception as exc:
            self._fail(f"打不开 {self.port}: {exc}")
            return
        try:
            while not self._stop.is_set():
                chunk = handle.read(4096)
                if not chunk:
                    continue
                pending = self._consume(pending, chunk.decode("utf-8", errors="replace"))
        finally:
            handle.close()
            if pending.strip():
                self._push(pending)

    def _consume(self, pending: str, text: str) -> str:
        data = pending + text
        parts = re.split(r"\r\n|\n|\r", data)
        tail = parts.pop()
        for part in parts:
            self._push(part)
        return tail
