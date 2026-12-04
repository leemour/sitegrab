"""Stands in for `ssh -N -D 127.0.0.1:PORT host`: a minimal SOCKS5 server, no auth, CONNECT only.

Each CONNECT is appended to the file named by FAKE_SSH_LOG, so a test can see traffic went through it.
`--fail` exits at once, like ssh with a refused key.
"""

import asyncio
import os
import socket
import struct
import sys


async def relay(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    finally:
        writer.close()


async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    _version, methods = await reader.readexactly(2)
    await reader.readexactly(methods)
    writer.write(b"\x05\x00")
    _version, _command, _reserved, kind = await reader.readexactly(4)
    if kind == 1:
        host = socket.inet_ntoa(await reader.readexactly(4))
    else:
        host = (await reader.readexactly((await reader.readexactly(1))[0])).decode()
    (port,) = struct.unpack("!H", await reader.readexactly(2))
    with open(os.environ["FAKE_SSH_LOG"], "a") as log:
        log.write(f"CONNECT {host}:{port}\n")
    upstream_reader, upstream_writer = await asyncio.open_connection(host, port)
    writer.write(b"\x05\x00\x00\x01" + socket.inet_aton("127.0.0.1") + struct.pack("!H", 0))
    await writer.drain()
    await asyncio.gather(relay(reader, upstream_writer), relay(upstream_reader, writer))


async def main() -> None:
    if "--fail" in sys.argv:
        print("Permission denied (publickey).", file=sys.stderr)
        sys.exit(255)
    bind = sys.argv[sys.argv.index("-D") + 1]
    host, port = bind.rsplit(":", 1)
    server = await asyncio.start_server(handle, host, int(port))
    async with server:
        await server.serve_forever()


asyncio.run(main())
