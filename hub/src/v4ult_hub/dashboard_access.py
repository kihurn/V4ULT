"""Who may use the dashboard (the owner, as ``tailscale serve`` names them), and how much
they may send.

Pure ASGI, so it covers the static files as well as the API.
"""

from fastapi.responses import JSONResponse

from v4ult_hub.access import refuse

_HEADER = b"tailscale-user-login"


class BodyLimitMiddleware:
    """413 for a body declared larger than ``limit``, before any of it is read.

    ``uploads`` gives the POST paths that may take more.
    """

    def __init__(self, app, limit: int, uploads: dict[str, int] | None = None) -> None:
        self._app = app
        self._limit = limit
        self._uploads = uploads or {}

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http":
            declared = dict(scope["headers"]).get(b"content-length", b"")
            upload = self._uploads.get(scope["path"]) if scope["method"] == "POST" else None
            if declared.isdigit() and int(declared) > (upload or self._limit):
                detail = "file too large" if upload else "note too large"
                await JSONResponse({"detail": detail}, 413)(scope, receive, send)
                return
        await self._app(scope, receive, send)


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
