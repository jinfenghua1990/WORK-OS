"""Pin LemonCloud finance API hosts to their mainland Aliyun ALB addresses.

Overseas GeoDNS answers japi-ai / jproapi-ai.ningmengyun.com with
155.102.209.202, which rejects TLS handshakes from cloud egress
(SSL alert handshake failure). The mainland ALB serves the same
*.ningmengyun.com certificate for the same SNI, so resolving the host to the
ALB address keeps TLS verification intact.
"""
import socket

_PINNED_HOSTS = {
    "japi-ai.ningmengyun.com": ("47.93.76.77", "182.92.233.125"),
    "jproapi-ai.ningmengyun.com": ("47.93.79.134", "60.205.1.45"),
}
_original_getaddrinfo = socket.getaddrinfo


def _pinned_getaddrinfo(host, *args, **kwargs):
    addresses = _PINNED_HOSTS.get(host) if isinstance(host, str) else None
    if not addresses:
        return _original_getaddrinfo(host, *args, **kwargs)
    results = []
    for address in addresses:
        try:
            results.extend(_original_getaddrinfo(address, *args, **kwargs))
        except OSError:
            continue
    if results:
        return results
    return _original_getaddrinfo(host, *args, **kwargs)


socket.getaddrinfo = _pinned_getaddrinfo
