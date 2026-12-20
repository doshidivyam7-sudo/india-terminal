"""India Terminal backend.

Building an HTTPS client loads the certificate bundle, which takes over a second on
Windows. Many parts of the terminal create short-lived clients (the NSE data server's
client creates one per call), and each of those would freeze the event loop for that
second. Build the default certificate setup once and share it.
"""
import functools

import httpx._config as _config
import httpx._transports.default as _transport

_original = _config.create_ssl_context


@functools.lru_cache(maxsize=4)
def _cached_default(trust_env: bool):
    return _original(verify=True, cert=None, trust_env=trust_env)


def _create_ssl_context(verify=True, cert=None, trust_env=True):
    if verify is True and cert is None:
        return _cached_default(bool(trust_env))
    return _original(verify=verify, cert=cert, trust_env=trust_env)


_config.create_ssl_context = _create_ssl_context
_transport.create_ssl_context = _create_ssl_context
