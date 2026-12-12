"""The development launcher with the local security runtime (DSQL-LITE-02A).

Development and test only. Run it instead of carelog.api.main:app, with
CARELOG_LOCAL_RUNTIME=enabled and the passwords of the capability accounts:

    uvicorn --factory devtools.local_app:create_app

It lives outside the carelog package on purpose: only here are the in-memory
development keys made (dev_keyring, dev_key_provider), so the production
application never imports a development key module. The application start
of carelog.api.main runs first (its startup security gate), then the local
runtime is built. build_local_runtime_parts refuses production, staging and
an unreadable mode, and any failed account check stops the start.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from carelog.api import main
from carelog.api.security_runtime import RUNTIME_ATTRIBUTE
from carelog.api.security_runtime import SecurityRuntime
from carelog.api.session_transport import load_allowed_origins
from carelog.security.dev_key_provider import DevKeyProvider
from carelog.security.dev_keyring import DevKeyring
from carelog.security.dev_keyring import generate_dev_key
from carelog.security.key_management import KEY_PURPOSE_AUTHENTICATOR_SEED
from carelog.security.key_management import KEY_PURPOSE_BUSINESS_FIELD
from carelog.security.key_management import KEY_PURPOSE_RECOVERY_CODE_DIGEST
from carelog.security.local_runtime import build_local_runtime_parts
from carelog.security.local_runtime import is_local_runtime_requested

KEY_PURPOSES = (
    KEY_PURPOSE_AUTHENTICATOR_SEED,
    KEY_PURPOSE_BUSINESS_FIELD,
    KEY_PURPOSE_RECOVERY_CODE_DIGEST,
)


def new_dev_key_provider(mode: str) -> DevKeyProvider:
    # New in-memory keys for every process: data of an earlier process cannot
    # be read, which is a development limit and never a production path.
    keys = []
    for purpose in KEY_PURPOSES:
        keys.append(
            generate_dev_key(key_purpose=purpose, kek_id="local-" + purpose, kek_version=1)
        )
    keyring = DevKeyring(environment=mode, keys=tuple(keys))
    return DevKeyProvider(keyring=keyring)


def install_local_runtime(app: FastAPI) -> None:
    # Builds the runtime only when CARELOG_LOCAL_RUNTIME asks for it. Every
    # account is checked first; any error stops the start.
    if not is_local_runtime_requested():
        return
    parts = build_local_runtime_parts(key_provider_factory=new_dev_key_provider)
    runtime = SecurityRuntime(allowed_origins=load_allowed_origins(), **parts)
    setattr(app.state, RUNTIME_ATTRIBUTE, runtime)


# The lifespan of carelog.api.main, read when this module is loaded and
# before create_app replaces it.
APPLICATION_LIFESPAN = main.app.router.lifespan_context


@asynccontextmanager
async def local_lifespan(app: FastAPI):
    async with APPLICATION_LIFESPAN(app):
        install_local_runtime(app)
        yield


def create_app() -> FastAPI:
    # Importing this module changes nothing; only the launcher calls this.
    main.app.router.lifespan_context = local_lifespan
    return main.app
