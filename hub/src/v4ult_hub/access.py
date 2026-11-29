"""Who may talk to the hub: an address allowlist, then a bearer token.

Pure ASGI, so the REST and MCP apps share it.
"""

import hmac
from ipaddress import ip_address, ip_network


class AccessMiddleware:
    def __init__(
        self,
        app,
        allowed_clients: list[str],
        token: str,
        open_paths: set[str] = frozenset({"/v1/health"}),
    ) -> None:
        if not token:
            raise ValueError("the hub token must not be empty")
        self._app = app
        # A bare address is a network of one; host bits set in a CIDR entry are refused.
        self._allowed = [ip_network(entry) for entry in allowed_clients]
        self._token = token.encode()
        self._open = frozenset(open_paths)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "lifespan":
            # Only the peer address: forwarding headers are anyone's to write.
            client = scope.get("client")
            if not client or not self._allows(client[0]):
                await _refuse(scope, send, 403, b"client not allowed")
                return
            if scope["path"] not in self._open and not self._authorized(scope):
                await _refuse(scope, send, 401, b"missing or wrong bearer token")
                return
        await self._app(scope, receive, send)

    def _allows(self, host: str) -> bool:
        try:
            address = ip_address(host)
        except ValueError:
            return False
        # A dual-stack socket reports IPv4 peers as ::ffff:a.b.c.d.
        address = getattr(address, "ipv4_mapped", None) or address
        return any(address in network for network in self._allowed)

    def _authorized(self, scope) -> bool:
        header = dict(scope["headers"]).get(b"authorization", b"")
        scheme, _, token = header.partition(b" ")
        # Bytes: compare_digest raises on non-ASCII str.
        return scheme.lower() == b"bearer" and hmac.compare_digest(token, self._token)


async def _refuse(scope, send, status: int, reason: bytes) -> None:
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 1008})
        return
    headers = [(b"content-type", b"text/plain"), (b"content-length", b"%d" % len(reason))]
    if status == 401:
        headers.append((b"www-authenticate", b"Bearer"))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": reason})
