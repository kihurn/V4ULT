"""The routes an app really serves, for the route checks of both REST APIs."""


def served_routes(routes, prefix=""):
    """``(method, path)`` of every route, looking inside included routers.

    FastAPI 0.165 keeps an included router as one entry of ``app.routes``, holding the
    router and the prefix it was included with. A route without methods (a mount, a
    websocket) is listed under its class name, so no check can overlook it.
    """
    found = []
    for route in routes:
        router = getattr(route, "original_router", None)
        if router is not None:
            found += served_routes(router.routes, prefix + route.include_context.prefix)
        else:
            path = prefix + route.path
            methods = getattr(route, "methods", None) or [type(route).__name__]
            found += [(method, path) for method in methods]
    return found
