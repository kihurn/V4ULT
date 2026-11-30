"""Who may use the dashboard: the owner, as ``tailscale serve`` names them.

Pure ASGI, so it covers the static files as well as the API.
"""

from v4ult_hub.access import refuse

_HEADER = b"tailscale-user-login"


class OwnerMiddleware:
    def __init__(self, app, owner: str) -> None:
        if not owner:
            raise ValueError("the dashboard owner must not be empty")
        self._app = app
        self._owner = owner.encode()

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "lifespan":
            client = scope.get("client")
            # The header is only ``tailscale serve``'s word when the peer is local.
            # Exactly one: with two, which is the proxy's would be a guess.
            sent = [value for name, value in scope["headers"] if name == _HEADER]
            if not client or client[0] != "127.0.0.1" or sent != [self._owner]:
                await refuse(scope, send, 403, b"not allowed")
                return
        await self._app(scope, receive, send)
