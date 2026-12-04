import socket
import sys
from pathlib import Path

import pytest
from src.cli import app
from src.crawler.config import TunnelConfig
from src.crawler.store import Status
from src.crawler.tunnel import Tunnel
from typer.testing import CliRunner

from tests.local_site import make_config
from tests.test_crawler import crawl, pages

FAKE_SSH = [sys.executable, str(Path(__file__).parent / "support" / "fake_ssh.py")]


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def ssh_log(tmp_path, monkeypatch):
    log = tmp_path / "ssh.log"
    log.touch()
    monkeypatch.setenv("FAKE_SSH_LOG", str(log))
    monkeypatch.setattr(Tunnel, "program", FAKE_SSH)
    return log


def describe_tunnel():
    def it_builds_the_ssh_command():
        tunnel = Tunnel(TunnelConfig(ssh_host="user@example.com", ssh_port=2222, socks_port=18080))
        assert tunnel.command() == [
            "/usr/bin/ssh",
            "-N",
            "-D",
            "127.0.0.1:18080",
            "-p",
            "2222",
            "-o",
            "ExitOnForwardFailure=yes",
            "-o",
            "ServerAliveInterval=30",
            "-o",
            "BatchMode=yes",
            "user@example.com",
        ]
        assert tunnel.proxy == "socks5h://127.0.0.1:18080"

    def it_crawls_through_the_tunnel_and_closes_it(site, tmp_path, ssh_log):
        settings = TunnelConfig(ssh_host="user@example.com", socks_port=free_port())
        config = make_config(site, tmp_path, start="/a")
        with Tunnel(settings) as tunnel:
            config.proxy = tunnel.proxy
            crawl(config)
            process = tunnel.process
        assert pages(config)["/a"].status == Status.DONE
        assert f"CONNECT 127.0.0.1:{site.url.rsplit(':', 1)[1]}" in ssh_log.read_text()
        assert process is not None and process.poll() is not None

    def it_reports_an_ssh_that_exits(ssh_log, monkeypatch):
        monkeypatch.setattr(Tunnel, "program", [*FAKE_SSH, "--fail"])
        with pytest.raises(RuntimeError, match="ssh to user@example.com exited with code 255"):
            with Tunnel(TunnelConfig(ssh_host="user@example.com", socks_port=free_port())):
                pass

    def it_refuses_a_port_that_is_already_taken(ssh_log):
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen()
            port = taken.getsockname()[1]
            with pytest.raises(RuntimeError, match=f"127.0.0.1:{port} is already in use"):
                with Tunnel(TunnelConfig(ssh_host="user@example.com", socks_port=port)):
                    pass


def describe_crawl_command_with_a_tunnel():
    def _write_site(site, tmp_path, port):
        site_file = tmp_path / "local.toml"
        site_file.write_text(
            f'name = "local"\nstart_urls = ["{site.url}/a"]\nbrowser = "never"\nmax_depth = 0\n'
            f'[limits]\ndelay = 0.0\n[tunnel]\nssh_host = "user@example.com"\nsocks_port = {port}\n'
        )
        return site_file

    def it_opens_the_tunnel_from_the_site_file(site, tmp_path, ssh_log):
        site_file = _write_site(site, tmp_path, free_port())
        result = CliRunner().invoke(app, ["crawl", str(site_file), "--data-dir", str(tmp_path)])
        assert result.exit_code == 0, result.output
        assert "tunnel: user@example.com" in result.stdout
        assert "CONNECT" in ssh_log.read_text()

    def it_goes_direct_when_told(site, tmp_path, ssh_log):
        site_file = _write_site(site, tmp_path, free_port())
        result = CliRunner().invoke(app, ["crawl", str(site_file), "--data-dir", str(tmp_path), "--direct"])
        assert result.exit_code == 0, result.output
        assert "direct: no tunnel" in result.stdout
        assert ssh_log.read_text() == ""


def describe_a_tunnel_left_by_a_killed_run():
    def it_takes_back_the_port_from_its_own_ssh(ssh_log, tmp_path):
        pid_file = tmp_path / "tunnel.pid"
        settings = TunnelConfig(ssh_host="user@example.com", socks_port=free_port())
        orphan = Tunnel(settings, pid_file).__enter__()
        assert orphan.process
        try:
            assert pid_file.read_text() == str(orphan.process.pid)
            with Tunnel(settings, pid_file) as fresh:
                assert fresh.process and fresh.process.pid != orphan.process.pid
                assert orphan.process.wait(timeout=5) is not None
            assert not pid_file.exists()
        finally:
            orphan._stop()

    def it_leaves_a_stranger_on_the_port_alone(ssh_log, tmp_path):
        pid_file = tmp_path / "tunnel.pid"
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen()
            port = taken.getsockname()[1]
            pid_file.write_text("1")
            with pytest.raises(RuntimeError, match=f"ss -ltnp 'sport = :{port}'"):
                with Tunnel(TunnelConfig(ssh_host="user@example.com", socks_port=port), pid_file):
                    pass
