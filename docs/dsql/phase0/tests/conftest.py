"""Pytest setup for the fully offline mock tests of the DSQL phase 0 probe suite.

Every test runs with a network and process block: no socket connect, no name
lookup, no subprocess, no psycopg connection, no real sleep and no input().
Tests that need one of these replace it with their own recording fake.
"""

import builtins
import os
import socket
import subprocess
import sys
import time

import psycopg
import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PHASE0_DIR = os.path.dirname(TESTS_DIR)

# python3 -I style runs do not add these folders, so do it here once.
if PHASE0_DIR not in sys.path:
    sys.path.insert(0, PHASE0_DIR)
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

BLOCK_MESSAGE = "network blocked in tests"
INPUT_MESSAGE = "input blocked in tests"


def blocked_call(*args, **kwargs):
    raise RuntimeError(BLOCK_MESSAGE)


def blocked_input(*args, **kwargs):
    raise RuntimeError(INPUT_MESSAGE)


@pytest.fixture(scope="session", autouse=True)
def session_network_block():
    """Block every way out of the process for the whole test session."""
    patcher = pytest.MonkeyPatch()
    patcher.setattr(socket.socket, "connect", blocked_call)
    patcher.setattr(socket.socket, "connect_ex", blocked_call)
    patcher.setattr(socket, "create_connection", blocked_call)
    patcher.setattr(socket, "getaddrinfo", blocked_call)
    patcher.setattr(socket, "gethostbyname", blocked_call)
    patcher.setattr(socket, "gethostbyname_ex", blocked_call)
    patcher.setattr(subprocess, "run", blocked_call)
    patcher.setattr(subprocess, "Popen", blocked_call)
    patcher.setattr(subprocess, "check_output", blocked_call)
    patcher.setattr(subprocess, "check_call", blocked_call)
    patcher.setattr(subprocess, "call", blocked_call)
    patcher.setattr(psycopg, "connect", blocked_call)
    patcher.setattr(psycopg.Connection, "connect", blocked_call)
    patcher.setattr(builtins, "input", blocked_input)
    yield
    patcher.undo()


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch, tmp_path):
    """No AWS_* variable survives; the AWS config files point to nothing."""
    names = list(os.environ.keys())
    for name in names:
        if name.startswith("AWS_"):
            monkeypatch.delenv(name, raising=False)
    missing_folder = os.path.join(str(tmp_path), "no-aws-here")
    monkeypatch.setenv("AWS_CONFIG_FILE", os.path.join(missing_folder, "config"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", os.path.join(missing_folder, "credentials"))


@pytest.fixture(autouse=True)
def sleep_calls(monkeypatch):
    """Replace time.sleep by a recorder (the list of requested seconds is the fixture value)."""
    calls = []

    def fake_sleep(seconds):
        calls.append(seconds)

    monkeypatch.setattr(time, "sleep", fake_sleep)
    return calls


@pytest.fixture(autouse=True)
def clean_registered_secrets():
    """The secret registry of the library is process wide: start and end every test empty."""
    import dsql_probe_lib as lib

    lib._registered_secrets.clear()
    yield
    lib._registered_secrets.clear()
