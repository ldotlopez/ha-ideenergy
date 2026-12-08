"""Guard: the test run itself must not be able to leave the machine."""

import socket

import pytest
from pytest_homeassistant.plugins import HASocketBlockedError


def test_internet_sockets_are_blocked() -> None:
    with pytest.warns(UserWarning), pytest.raises(HASocketBlockedError):
        socket.socket(socket.AF_INET, socket.SOCK_STREAM)

    # The plugin fails any test that tried to open a socket; this one is expected
    HASocketBlockedError.instances.clear()
