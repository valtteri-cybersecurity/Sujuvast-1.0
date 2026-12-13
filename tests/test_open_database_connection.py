"""open_database_connection: S1 and S2 of the DSQL Security Contract v2.

S2: a settings object that a caller built by hand (or changed after the
loader) is checked again: the Aurora DSQL endpoint host and the root
certificate file, before any credential is fetched or any connection made.

S1: only postgres_connection itself and the development smoke tool
(devtools/dsql_live_smoke.py) may call open_database_connection; the
runtime goes through get_postgres_connection.
"""

import ast
import dataclasses
import os
from pathlib import Path

import pytest

from carelog.config.errors import ConfigurationError
from carelog.database import database_settings
from carelog.database.postgres_connection import open_database_connection
from tests.test_dsql_engine_settings import CountingProvider
from tests.test_dsql_engine_settings import SYNTHETIC_PEM
from tests.test_dsql_engine_settings import build_development
from tests.test_dsql_engine_settings import clean_environment  # noqa: F401 (autouse fixture)
from tests.test_dsql_engine_settings import install_connect_recorder
from tests.test_dsql_engine_settings import make_dsql_mapping
from tests.test_dsql_engine_settings import root_cert  # noqa: F401 (fixture)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OPENER_NAME = "open_database_connection"
ALLOWED_OPENER_CALLERS = (
    "carelog/database/postgres_connection.py",
    "devtools/dsql_live_smoke.py",
)
SCANNED_DIRECTORIES = ("carelog", "devtools")


def checked_dsql_settings(root_cert):
    return build_development(make_dsql_mapping(root_cert))


def test_loader_built_dsql_settings_still_connect(root_cert, monkeypatch):
    recorder = install_connect_recorder(monkeypatch)
    provider = CountingProvider()

    assert open_database_connection(
        checked_dsql_settings(root_cert), credential_provider=provider
    ) == "fake-connection"
    assert provider.calls == 1
    assert len(recorder.calls) == 1


@pytest.mark.parametrize(
    "host",
    [
        "db.example.internal",
        "abcdefghijklmnopqrstuvwx12.dsql.us-east-1.on.aws",
        "abcdefghijklmnopqrstuvwx12.dsql.eu-north-1.on.aws.evil.example",
        "127.0.0.1",
    ],
)
def test_a_hand_built_dsql_host_is_refused_before_any_token(root_cert, monkeypatch, host):
    recorder = install_connect_recorder(monkeypatch)
    provider = CountingProvider()
    settings = dataclasses.replace(checked_dsql_settings(root_cert), host=host)

    with pytest.raises(ConfigurationError):
        open_database_connection(settings, credential_provider=provider)

    assert provider.calls == 0
    assert recorder.calls == []


def test_a_hand_built_root_path_is_read_and_checked_again(root_cert, tmp_path, monkeypatch):
    recorder = install_connect_recorder(monkeypatch)
    provider = CountingProvider()
    checked = checked_dsql_settings(root_cert)

    writable = tmp_path / "writable-root.pem"
    writable.write_text(SYNTHETIC_PEM)
    os.chmod(writable, 0o666)
    not_a_certificate = tmp_path / "not-a-certificate.pem"
    not_a_certificate.write_text("not a certificate\n")
    os.chmod(not_a_certificate, 0o644)
    link = tmp_path / "link-root.pem"
    link.symlink_to(root_cert)

    refused_paths = (
        "system",
        "relative-root.pem",
        str(tmp_path / "missing-root.pem"),
        str(writable),
        str(not_a_certificate),
        str(link),
    )
    for path in refused_paths:
        settings = dataclasses.replace(checked, sslrootcert=path)
        with pytest.raises(ConfigurationError):
            open_database_connection(settings, credential_provider=provider)

    assert provider.calls == 0
    assert recorder.calls == []


def test_a_root_file_swapped_after_loading_is_refused(root_cert, monkeypatch):
    # The file passed the loader, then became writable by others.
    recorder = install_connect_recorder(monkeypatch)
    provider = CountingProvider()
    settings = checked_dsql_settings(root_cert)
    os.chmod(root_cert, 0o666)

    with pytest.raises(ConfigurationError):
        open_database_connection(settings, credential_provider=provider)

    assert provider.calls == 0
    assert recorder.calls == []


def test_the_recheck_uses_the_loader_rules(monkeypatch, root_cert):
    # One implementation of the root file rules: the connection calls the
    # same check as the loader.
    calls = []

    def recording_check(path):
        calls.append(path)
        return database_settings._read_checked_root_certificate(path)

    from carelog.database import postgres_connection

    monkeypatch.setattr(postgres_connection, "check_root_certificate_file", recording_check)
    install_connect_recorder(monkeypatch)

    open_database_connection(checked_dsql_settings(root_cert), credential_provider=CountingProvider())

    assert calls == [str(root_cert)]


def opener_users(root, directories):
    users = []
    for directory in directories:
        for path in sorted((root / directory).rglob("*.py")):
            relative = str(path.relative_to(root))
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                name = None
                if isinstance(node, ast.Name):
                    name = node.id
                elif isinstance(node, ast.Attribute):
                    name = node.attr
                elif isinstance(node, ast.alias):
                    name = node.name
                if name == OPENER_NAME and relative not in users:
                    users.append(relative)
    return users


def test_only_the_connection_module_and_the_smoke_tool_use_the_opener():
    users = opener_users(PROJECT_ROOT, SCANNED_DIRECTORIES)

    for user in users:
        assert user in ALLOWED_OPENER_CALLERS
    assert "carelog/database/postgres_connection.py" in users


def test_the_scan_finds_a_planted_use(tmp_path):
    package = tmp_path / "carelog" / "services"
    package.mkdir(parents=True)
    (package / "planted.py").write_text(
        "from carelog.database import postgres_connection\n"
        "def read(settings):\n"
        "    return postgres_connection.open_database_connection(settings)\n",
        encoding="utf-8",
    )

    assert opener_users(tmp_path, ("carelog",)) == ["carelog/services/planted.py"]


@pytest.mark.parametrize("name", ["PGSSLMAXPROTOCOLVERSION", "PGSERVICEFILE", "PGPASSWORD", "pghost"])
def test_a_pg_variable_of_the_process_is_refused_before_any_token(root_cert, monkeypatch, name):
    # libpq reads these from the process itself; a hand-built settings
    # object must not get around the loader's check.
    recorder = install_connect_recorder(monkeypatch)
    provider = CountingProvider()
    settings = checked_dsql_settings(root_cert)
    monkeypatch.setenv(name, "1")

    with pytest.raises(ConfigurationError, match="PG environment variables"):
        open_database_connection(settings, credential_provider=provider)

    assert provider.calls == 0
    assert recorder.calls == []
