"""A minimal IMAP server for tests: just enough of RFC 3501 for core.channels.email.imap.

It records every command, so tests can assert that the client only reads
(EXAMINE, BODY.PEEK) and never changes the mailbox (no SELECT, STORE, COPY, EXPUNGE).
"""

import re
import socketserver
import threading
from typing import Any

USER, PASSWORD = "buro@ornekhukuk.test", "test-password"


class _Handler(socketserver.StreamRequestHandler):
    server: "_Server"

    def _send(self, data: bytes | str) -> None:
        self.wfile.write(data.encode() if isinstance(data, str) else data)

    def handle(self) -> None:
        state = self.server.state
        self._send("* OK fake IMAP ready\r\n")
        while True:
            line = self.rfile.readline()
            if not line:
                return
            text = line.decode().rstrip("\r\n")
            tag, _, rest = text.partition(" ")
            command, _, args = rest.partition(" ")
            command = command.upper()
            if command == "UID":
                sub, _, args = args.partition(" ")
                command = f"UID {sub.upper()}"
            state["commands"].append(f"{command} {args}".strip())
            messages: dict[int, bytes] = state["messages"]
            if command == "CAPABILITY":
                self._send(f"* CAPABILITY IMAP4rev1\r\n{tag} OK done\r\n")
            elif command == "LOGIN":
                user, password = (a.strip('"') for a in args.split(" ", 1))
                ok = user == USER and password == PASSWORD
                self._send(f"{tag} OK logged in\r\n" if ok else f"{tag} NO bad credentials\r\n")
            elif command == "EXAMINE":
                self._send(
                    f"* {len(messages)} EXISTS\r\n"
                    f"* OK [UIDVALIDITY {state['uidvalidity']}] UIDs valid\r\n"
                    f"{tag} OK [READ-ONLY] done\r\n"
                )
            elif command == "UID SEARCH":
                match = re.fullmatch(r"UID (\d+):\*", args)
                assert match, args
                start = int(match.group(1))
                uids = sorted(messages)
                # Like a real server: "n:*" includes the highest UID even if it is below n.
                found = [u for u in uids if u >= start] or uids[-1:]
                self._send(f"* SEARCH {' '.join(map(str, found))}\r\n{tag} OK done\r\n")
            elif command == "UID FETCH":
                uid_text, _, what = args.partition(" ")
                uid = int(uid_text)
                assert what == "(BODY.PEEK[])", what
                seq = sorted(messages).index(uid) + 1
                body = messages[uid]
                self._send(f"* {seq} FETCH (UID {uid} BODY[] {{{len(body)}}}\r\n".encode())
                self._send(body + b")\r\n")
                self._send(f"{tag} OK done\r\n")
            elif command == "LOGOUT":
                self._send(f"* BYE\r\n{tag} OK bye\r\n")
                return
            else:
                self._send(f"{tag} BAD not supported by the fake server\r\n")


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True
    state: dict[str, Any]


class FakeImapServer:
    def __init__(self, messages: dict[int, bytes] | None = None, uidvalidity: int = 1) -> None:
        self.server = _Server(("127.0.0.1", 0), _Handler)
        self.server.state = {
            "messages": dict(messages or {}),
            "uidvalidity": uidvalidity,
            "commands": [],
        }
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        return int(self.server.server_address[1])

    @property
    def messages(self) -> dict[int, bytes]:
        result: dict[int, bytes] = self.server.state["messages"]
        return result

    @property
    def commands(self) -> list[str]:
        result: list[str] = self.server.state["commands"]
        return result

    def set_uidvalidity(self, value: int) -> None:
        self.server.state["uidvalidity"] = value

    def __enter__(self) -> "FakeImapServer":
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()
