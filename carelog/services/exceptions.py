# Service layer exceptions.
#
# These exceptions describe business and authorization failures without
# any knowledge of HTTP or FastAPI. The API layer converts them into
# HTTP responses in its exception handlers.
#
# Each exception inherits a built-in exception, so existing code and
# tests that catch ValueError or PermissionError keep working.


# Raised when a user ID does not match any user in the users table.
class UserNotFoundError(ValueError):
    pass


# Raised when the user exists but has been deactivated (is_active is false).
class InactiveUserError(PermissionError):
    pass


# Raised when the user's role is not one of the allowed roles (ALLOWED_ROLES).
class InvalidUserRoleError(PermissionError):
    pass

# Raised when an operation requires administrator privileges.
class AdminRequiredError(PermissionError):
    pass

#Raised when user input fails validation.
class InputValidationError(ValueError):
    pass


# Raised when the customer profile that an operation needs may not be used in
# this deployment or organization (carelog/services/profile_gate.py). The
# message is fixed.
class CustomerProfileRefusedError(PermissionError):
    pass


# Raised when the protected storage of the alias nickname is not available: no
# approved encryption or storage exists. Nothing was saved. The message is
# fixed.
class AliasStorageUnavailableError(RuntimeError):
    pass


# Raised when another client of the same organization already has the
# nickname (the UNIQUE constraint of the lookup digest refused it). The API
# answers 409 with a fixed body; it never names the other client.
class AliasNicknameTakenError(ValueError):
    pass


# Raised when a record refers to a client that does not exist.
class ClientNotFoundError(ValueError):
    pass


# Raised when a record refers to a visit that does not exist, or to another
# worker's visit.
class VisitNotFoundError(ValueError):
    pass


# Raised when a record refers to a service that does not exist.
class ServiceNotFoundError(ValueError):
    pass


# Raised when the user chosen as the new worker of a record does not exist
# or may not work. This is a problem of the input, not of the caller, so
# it is an InputValidationError. It is also a PermissionError, so existing
# code that catches that keeps working.
class InvalidTargetUserError(InputValidationError, PermissionError):
    pass


# Raised when another account already uses the email address. Letter case
# does not matter. The message never contains the address.
class DuplicateEmailError(InputValidationError):
    pass


# Raised when a change would leave no active admin.
class LastActiveAdminError(InputValidationError):
    pass


# Raised when an admin tries to deactivate their own account.
class SelfDeactivationError(InputValidationError):
    pass


# Raised when the caller may not act in the selected organization: no active
# membership, an inactive organization, or a session that is no longer valid
# in the transaction (SEC-V1-02). The message never tells which of these it
# was, so it does not reveal whether an organization exists.
class OrganizationAccessDeniedError(PermissionError):
    pass


# SEC-V1-04. The exceptions below are raised by the invitation and the
# organization provisioning services. Each message is fixed and never holds an
# address, a name, a token or an identifier of another organization.


# Raised when an invitation does not exist in the selected organization. An
# invitation of another organization is not found either.
class InvitationNotFoundError(ValueError):
    pass


# Raised when the organization has reached the cap of open invitations. The
# cap is a fact of the caller's own organization, so it leaks nothing.
class InvitationLimitError(InputValidationError):
    pass


# Raised when the caller has no unrevoked platform permission for the
# operation, or the session or the account is not current in the
# transaction. It is a OrganizationAccessDeniedError, so it is answered like
# every other refusal of access (403), and it never tells which check failed.
class PlatformAccessDeniedError(OrganizationAccessDeniedError):
    pass


# Raised when a protected write needs a step-up proof that is missing, spent,
# expired or bound to another session, purpose, generation or credential. The
# API answers it with 403 and the detail "Step-up required".
class StepUpRequiredError(PermissionError):
    pass


# Raised when a provisioning request key was used before with another name or
# industry (another request digest).
class ProvisioningConflictError(InputValidationError):
    pass


# Raised when the founder has used the provisioning quota of the current
# window.
class ProvisioningQuotaError(InputValidationError):
    pass


# Raised when the organization was provisioned and committed, but its key
# scope could not be prepared afterwards (the key hook of SEC-V1-05 failed).
# The organization exists. The client repeats the request with the same
# request key: the replay returns the stored organization and calls the hook
# again. The API answers 503. The message never holds the cause.
class OrganizationKeyPreparationError(RuntimeError):
    pass


# Raised when a protected transaction failed with a database error and was
# certainly rolled back: nothing of it was saved (SEC-V1-04D-R4B, H3). The
# client may repeat the request. The API answers 503 "Service unavailable".
# The message is fixed and never holds the driver error.
class TransactionRolledBackError(RuntimeError):
    pass


# Receipt storage (RECEIPT-02). The messages are fixed and never hold a
# merchant, a note, an amount or file content.

# Raised when a receipt does not exist, is deleted, or belongs to another
# organization or worker. The three cases give the same error.
class ReceiptNotFoundError(ValueError):
    pass


# Raised when a receipt write could not be applied because the row changed
# at the same time (a revision or state check refused it). The client may
# read the receipt again and retry.
class ReceiptConflictError(ValueError):
    pass


# Raised when the merchant, the notes or a file of a receipt cannot be
# protected: the organization write gate of the Security Layer is closed or
# no key is available. Nothing was saved.
class ReceiptProtectionUnavailableError(RuntimeError):
    pass


# Raised when the file of a receipt cannot be given: none is stored, its row
# is not in the stored state, or its object failed the integrity checks. No
# partial content is ever given.
class ReceiptFileUnavailableError(RuntimeError):
    pass


# Raised when a receipt request is over a rate limit (R7). retry_after_seconds
# tells only when to try again, never which limit applied.
class ReceiptRateLimitedError(RuntimeError):
    def __init__(self, retry_after_seconds: int):
        super().__init__("Too many requests")
        self.retry_after_seconds = retry_after_seconds
