"""Proof that the session wide block of conftest.py works."""

import builtins
import os
import socket
import subprocess
import time

import psycopg
import pytest

BLOCK_TEXT = "network blocked in tests"


def call_socket_connect():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.connect(("127.0.0.1", 9))
    finally:
        sock.close()


def call_create_connection():
    socket.create_connection(("127.0.0.1", 9), timeout=1)


def call_getaddrinfo():
    socket.getaddrinfo("example.invalid", 443)


def call_gethostbyname():
    socket.gethostbyname("example.invalid")


def call_subprocess_run():
    subprocess.run(["true"])


def call_subprocess_popen():
    subprocess.Popen(["true"])


def call_subprocess_check_output():
    subprocess.check_output(["true"])


def call_psycopg_connect():
    psycopg.connect("host=example.invalid dbname=postgres")


def call_psycopg_connection_connect():
    psycopg.Connection.connect("host=example.invalid dbname=postgres")


BLOCKED_FUNCTIONS = (
    call_socket_connect,
    call_create_connection,
    call_getaddrinfo,
    call_gethostbyname,
    call_subprocess_run,
    call_subprocess_popen,
    call_subprocess_check_output,
    call_psycopg_connect,
    call_psycopg_connection_connect,
)


def test_every_blocked_function_raises():
    for function in BLOCKED_FUNCTIONS:
        with pytest.raises(RuntimeError) as excinfo:
            function()
        assert str(excinfo.value) == BLOCK_TEXT, function.__name__


def test_input_is_blocked():
    with pytest.raises(RuntimeError) as excinfo:
        builtins.input("prompt")
    assert str(excinfo.value) == "input blocked in tests"


def test_sleep_is_a_recorder(sleep_calls):
    started = time.monotonic()
    result = time.sleep(30)
    assert result is None
    assert time.monotonic() - started < 5
    assert sleep_calls == [30]


def test_aws_environment_is_isolated(tmp_path):
    for name in os.environ:
        if name.startswith("AWS_"):
            assert name in ("AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE"), name
    for name in ("AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE"):
        path = os.environ[name]
        assert path.startswith(str(tmp_path))
        assert not os.path.exists(path)
