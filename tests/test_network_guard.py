"""The core suite must stay offline: check the guard in conftest.py."""

import socket

import pytest
import requests


def test_core_test_cannot_reach_remote_host():
    with pytest.raises(OSError, match="core test tried to reach"):
        requests.get("https://example.org/", timeout=5)


def test_core_test_cannot_resolve_remote_host():
    with pytest.raises(OSError, match="core test tried to reach"):
        socket.getaddrinfo("example.org", 443)


def test_core_test_can_resolve_localhost():
    assert socket.getaddrinfo("localhost", 80)
