from fastapi import Request


def client_ip(request: Request, trusted_proxy_count: int) -> str:
    """Best-effort client address.

    With no trusted proxy the socket peer is used. Behind N trusted proxies the
    address is taken N entries from the right of X-Forwarded-For, because
    entries further left are client-controlled and can be spoofed.
    """
    peer = request.client.host if request.client else "unknown"
    if trusted_proxy_count <= 0:
        return peer
    forwarded = [
        part.strip()
        for part in request.headers.get("x-forwarded-for", "").split(",")
        if part.strip()
    ]
    if len(forwarded) < trusted_proxy_count:
        return peer
    return forwarded[-trusted_proxy_count]
