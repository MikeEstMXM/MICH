"""No test may reach a vendor: a connection to anything but this machine fails the test, so a client built without a fake opener cannot
call FinzData or Yahoo (the redirect tests talk to a server of their own on 127.0.0.1)."""
import socket

import pytest

LOCAL = {"127.0.0.1", "::1", "localhost"}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    connect, lookup = socket.socket.connect, socket.getaddrinfo

    def guard(real):
        def inner(first, *a, **k):
            target = a[0] if isinstance(first, socket.socket) else first
            host = target[0] if isinstance(target, tuple) else target
            if host not in LOCAL:
                raise AssertionError(f"a test tried to reach {host}; give the client a fake opener")
            return real(first, *a, **k)
        return inner
    monkeypatch.setattr(socket.socket, "connect", guard(connect))
    monkeypatch.setattr(socket, "getaddrinfo", guard(lookup))
