"""Install the inert Profile Grant guard as definer contract version 29."""

from carelog.database.profile_grant_permissions_candidate import apply_guard_function


def upgrade(cursor):
    apply_guard_function(cursor)
