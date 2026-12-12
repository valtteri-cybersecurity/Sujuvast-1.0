from psycopg import Cursor

from carelog.database.repositories.bump_account_fence import bump_account_fence
from carelog.database.repositories.bump_user_authorization_fences import (
    bump_user_authorization_fences,
)

# The longest wait for one lock (SEC-V1-04D-R4B), in milliseconds. It bounds
# the fence, marker and foreign key waits of the user-facing auth write
# transactions. A longer wait ends the statement with SQLSTATE 55P03: the
# transaction is rolled back and the answer is the generic 503, never
# retried. bump_security_fences itself sets no timeout (the operator
# commands keep their own, longer bound).
FENCE_LOCK_TIMEOUT_MS = 5000


def bump_security_fences(cursor: Cursor, user_id: int) -> bool:

    # The fences of one identity (SEC-V1-04, "fences(U)" of the design): the
    # account fence first, then the fence of every membership of the user
    # (SEC-18). Every change of the security state of an identity (a
    # generation, a credential, an authenticator, a recovery set, the
    # lifecycle state or a platform permission) calls this BEFORE it reads the
    # state, in the same transaction.
    # Returns False if the identity has no account fence row. The caller must
    # then refuse and roll back: a missing row fails closed.
    if not bump_account_fence(cursor, user_id):
        return False

    bump_user_authorization_fences(cursor, user_id)

    return True
