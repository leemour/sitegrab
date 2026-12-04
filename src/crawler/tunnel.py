import os
import signal
import socket
import subprocess
import time
from pathlib import Path
from types import TracebackType

from src.crawler.config import TunnelConfig


class Tunnel:
    """`ssh -D`: a SOCKS proxy on this machine whose traffic leaves from the SSH server."""

    program = ["/usr/bin/ssh"]

    def __init__(self, config: TunnelConfig, pid_file: Path | None = None) -> None:
        self.config = config
        self.pid_file = pid_file
        self.process: subprocess.Popen[bytes] | None = None

    @property
    def address(self) -> str:
        return f"127.0.0.1:{self.config.socks_port}"

    @property
    def proxy(self) -> str:
        # socks5h resolves names on the server, so DNS does not leak this machine's location either.
        return f"socks5h://{self.address}"

    def command(self) -> list[str]:
        return [
            *self.program,
            "-N",
            "-D",
            self.address,
            "-p",
            str(self.config.ssh_port),
            "-o",
            "ExitOnForwardFailure=yes",
            "-o",
            "ServerAliveInterval=30",
            "-o",
            "BatchMode=yes",
            self.config.ssh_host,
        ]

    def __enter__(self) -> Tunnel:
        # A stale listener on the port would pass the readiness check below and route traffic who knows where.
        if self._port_open() and not self._reclaim():
            port = self.config.socks_port
            raise RuntimeError(
                f"{self.address} is already in use; see `ss -ltnp 'sport = :{port}'`, or change socks_port"
            )
        self.process = subprocess.Popen(self.command())
        if self.pid_file:
            self.pid_file.parent.mkdir(parents=True, exist_ok=True)
            self.pid_file.write_text(str(self.process.pid))
        deadline = time.monotonic() + self.config.connect_wait
        while time.monotonic() < deadline:
            if self._port_open():
                return self
            if (code := self.process.poll()) is not None:
                raise RuntimeError(
                    f"ssh to {self.config.ssh_host} exited with code {code}; see the error above"
                )
            time.sleep(0.2)
        self._stop()
        raise RuntimeError(f"no SOCKS tunnel on {self.address} after {self.config.connect_wait:g}s")

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self._stop()

    # A SIGKILLed run leaves its ssh holding the port. Stop it only when the pid file names it and its
    # command line is exactly ours, so a stranger's process on the port is never touched.
    def _reclaim(self) -> bool:
        if not self.pid_file or not self.pid_file.exists():
            return False
        try:
            pid = int(self.pid_file.read_text())
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[:-1]
        except ValueError, OSError:
            return False
        if [part.decode() for part in cmdline] != self.command():
            return False
        os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + 5
        while self._port_open() and time.monotonic() < deadline:
            time.sleep(0.1)
        return not self._port_open()

    def _port_open(self) -> bool:
        try:
            socket.create_connection(("127.0.0.1", self.config.socks_port), timeout=0.5).close()
            return True
        except OSError:
            return False

    def _stop(self) -> None:
        if self.pid_file:
            self.pid_file.unlink(missing_ok=True)
        if self.process is None or self.process.poll() is not None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
