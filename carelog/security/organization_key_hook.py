"""The key hook of organization provisioning (SEC-V1-04, design section 11.3).

When an organization is provisioned, its key scope has to be made ready
(SEC-V1-05: per organization keys and a key state gate for business writes).
This module only defines the seam. OrganizationKeyHook.prepare is called AFTER
the provisioning transaction committed, and again on every replay of the same
request, so it must be idempotent: calling it twice for one organization leaves
one key scope.

The default, DevelopmentOrganizationKeyHook, does nothing. It creates no key,
no AWS resource and no record. It is for development and tests only, and the
runtime refuses it in production and staging (is_development is True): there
the hook of SEC-V1-05 must be wired. A failing hook is not hidden: the
provisioning request then fails, the organization stays, and the client repeats
the request with the same request key, which replays the stored organization
and calls the hook again.
"""

from typing import Protocol


class OrganizationKeyHook(Protocol):
    """What the provisioning service calls after the commit."""

    def prepare(self, organization_id: int) -> None:
        """Make the key scope of the organization ready. Idempotent."""


class DevelopmentOrganizationKeyHook:
    """A hook that does nothing. Refused in production and staging."""

    # The runtime wiring refuses a hook with this flag in production and
    # staging. A production hook does not carry it.
    is_development = True

    def prepare(self, organization_id: int) -> None:
        if type(organization_id) is not int:
            raise TypeError("organization_id must be an int")
        if organization_id < 1:
            raise ValueError("invalid organization_id")
        # No key, no resource and no record is made here (SEC-V1-05).

    def __repr__(self) -> str:
        return "DevelopmentOrganizationKeyHook()"


def is_organization_key_hook(value: object) -> bool:
    """Tell whether a value has the shape of a key hook (a prepare method)."""
    return callable(getattr(value, "prepare", None))


def is_development_key_hook(value: object) -> bool:
    """Tell whether a hook is a development hook that production must refuse."""
    return getattr(value, "is_development", False) is True
