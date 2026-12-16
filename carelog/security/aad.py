"""Additional authenticated data (AAD) for encrypted fields.

AES-GCM can authenticate extra data without encrypting it. CareLog uses this
to tie every ciphertext to its context. Decryption succeeds only if exactly
the same bytes are built again, so a ciphertext that is moved to another
record or field is rejected.

AAD version 1 is always 61 bytes. The parts are in this order and all numbers
are unsigned big-endian integers:

    magic "CLAD"       4 bytes
    AAD version        1 byte
    payload format     1 byte
    algorithm suite    1 byte
    scope id           16 bytes
    purpose id         2 bytes
    resource id        2 bytes
    field id           2 bytes
    record id          8 bytes
    revision           8 bytes
    DEK id             16 bytes

The scope id identifies one deployment. The DEK id identifies the data
encryption key of one stored value.

The AAD is not stored in the encrypted payload. The caller must build it again
from trusted values: its own deployment scope, the field and record that the
user is authorized to access, the expected revision and the DEK id of the
protected database row. None of these may be chosen by the request body.

Organizations (SEC-V1-02). Every business row has a permanent
organization_id (migration 22), and the authorization layer gives the
organization of the operation (carelog/services/authorization.py). Version 1
does not bind it. Version 1 bytes are never changed.

AAD version 2 (SEC-V1-05) binds the organization, the client and the profile
type, and for the alias nickname its blind index. It is always 111 bytes:

    magic "CLAD"          4 bytes
    AAD version (2)       1 byte
    payload format        1 byte
    algorithm suite       1 byte
    scope id              16 bytes
    purpose id            2 bytes
    resource id           2 bytes
    field id              2 bytes
    organization id       8 bytes
    client id             8 bytes
    profile type          1 byte
    record id             8 bytes
    revision              8 bytes
    blind index version   1 byte
    blind index           32 bytes
    DEK id                16 bytes

The organization id comes from the authorized actor, never from a request.
The client id and the profile type follow one strict rule per resource
(_check_binding_rules). Version 2 approves only the business fields of the
organization-owned resources and the client nickname; the user profile fields
and the authenticator seed are user-global and stay version 1.

The AAD contains only identifiers and codes. Never add names, contact details
or other personal data to it. The blind index of the nickname is a keyed
digest (pseudonymous personal data): it is bound here, never logged.
"""

import struct
from dataclasses import dataclass
from dataclasses import field as dataclass_field

AAD_MAGIC = b"CLAD"
AAD_VERSION = 1

# The payload format and algorithm suite that AAD version 1 binds. They are
# fixed here and not taken from aead.py, so that a later change of the writer
# cannot silently change the AAD of data that is already encrypted.
AAD_V1_PAYLOAD_FORMAT = 1
AAD_V1_ALGORITHM_SUITE = 1

# ">" means big-endian without padding. Every part has a fixed width, so two
# different contexts can never produce the same bytes. The total size must
# equal AAD_BYTE_LENGTH in aead.py.
AAD_LAYOUT = ">4sBBB16sHHHQQ16s"

SCOPE_ID_BYTE_LENGTH = 16
DEK_ID_BYTE_LENGTH = 16

# AAD version 2 (SEC-V1-05). Fixed here for the same reason as version 1.
AAD_VERSION_2 = 2
AAD_V2_PAYLOAD_FORMAT = 1
AAD_V2_ALGORITHM_SUITE = 1
AAD_V2_LAYOUT = ">4sBBB16sHHHQQBQQB32s16s"
AAD_V1_BYTE_LENGTH = 61
AAD_V2_BYTE_LENGTH = 111

# The profile type codes of version 2. Never change or reuse a number.
PROFILE_TYPE_NONE = 0
# The person customer: ProfileType.PERSON on the alias branch.
PROFILE_TYPE_BUSINESS_CUSTOMER = 1
PROFILE_TYPE_ALIAS_CUSTOMER = 2
PROFILE_TYPES = (
    PROFILE_TYPE_NONE,
    PROFILE_TYPE_BUSINESS_CUSTOMER,
    PROFILE_TYPE_ALIAS_CUSTOMER,
)

# The blind index of version 2. Version 1 means the rule alias-unique-v1 with
# HMAC-SHA-256 (carelog/security/alias_nickname_protection.py on the alias
# branch). Version 0 means no blind index: 32 zero bytes are bound.
BLIND_INDEX_VERSION_NONE = 0
BLIND_INDEX_VERSION_ALIAS_UNIQUE_V1 = 1
BLIND_INDEX_BYTE_LENGTH = 32

# A client id of 0 means that the record has no fixed client.
NO_CLIENT_ID = 0

# Record ids and revisions start at 1. The upper limit is the largest value of
# a PostgreSQL bigint column.
MIN_NUMBER = 1
MAX_NUMBER = 2**63 - 1

# The numbers below become part of encrypted data. Never change an assigned
# number or reuse it for something else, or old data can no longer be read.
PURPOSE_BUSINESS_FIELD = 1
PURPOSE_AUTHENTICATOR_SEED = 2

RESOURCE_VISIT_NOTE_REVISION = 1
RESOURCE_CLIENT = 2
RESOURCE_VISIT = 3
RESOURCE_EXPENSE = 4
RESOURCE_SAVED_TRIP = 5
RESOURCE_VISIT_TRIP_LEG = 6
RESOURCE_USER_PROFILE = 7
RESOURCE_AUTHENTICATOR_REGISTRATION = 8

# Each approved field is a (purpose id, resource id, field id) tuple.
VISIT_NOTE_CONTENT = (PURPOSE_BUSINESS_FIELD, RESOURCE_VISIT_NOTE_REVISION, 1)

CLIENT_STREET_ADDRESS = (PURPOSE_BUSINESS_FIELD, RESOURCE_CLIENT, 1)
CLIENT_POSTAL_CODE = (PURPOSE_BUSINESS_FIELD, RESOURCE_CLIENT, 2)
CLIENT_CITY = (PURPOSE_BUSINESS_FIELD, RESOURCE_CLIENT, 3)
CLIENT_PHONE = (PURPOSE_BUSINESS_FIELD, RESOURCE_CLIENT, 4)
CLIENT_EMAIL = (PURPOSE_BUSINESS_FIELD, RESOURCE_CLIENT, 5)
CLIENT_FIRST_NAME = (PURPOSE_BUSINESS_FIELD, RESOURCE_CLIENT, 6)
CLIENT_LAST_NAME = (PURPOSE_BUSINESS_FIELD, RESOURCE_CLIENT, 7)

VISIT_DESCRIPTION = (PURPOSE_BUSINESS_FIELD, RESOURCE_VISIT, 1)

EXPENSE_DESCRIPTION = (PURPOSE_BUSINESS_FIELD, RESOURCE_EXPENSE, 1)
# Receipt storage (RECEIPT-SEC-01). Approved only in version 2: the merchant
# and the notes of a receipt as one sealed value, and the content of a stored
# receipt file (chunked payload format 2; revision = attachment id).
EXPENSE_RECEIPT_DETAILS = (PURPOSE_BUSINESS_FIELD, RESOURCE_EXPENSE, 2)
EXPENSE_ATTACHMENT_CONTENT = (PURPOSE_BUSINESS_FIELD, RESOURCE_EXPENSE, 3)

SAVED_TRIP_START_LOCATION = (PURPOSE_BUSINESS_FIELD, RESOURCE_SAVED_TRIP, 1)
SAVED_TRIP_DESTINATION = (PURPOSE_BUSINESS_FIELD, RESOURCE_SAVED_TRIP, 2)

TRIP_LEG_START_LOCATION = (PURPOSE_BUSINESS_FIELD, RESOURCE_VISIT_TRIP_LEG, 1)
TRIP_LEG_DESTINATION = (PURPOSE_BUSINESS_FIELD, RESOURCE_VISIT_TRIP_LEG, 2)

# The nickname (Kutsumanimi) of an alias client. Approved only in version 2.
CLIENT_NICKNAME = (PURPOSE_BUSINESS_FIELD, RESOURCE_CLIENT, 8)

USER_PROFILE_EMAIL = (PURPOSE_BUSINESS_FIELD, RESOURCE_USER_PROFILE, 1)
USER_PROFILE_DISPLAY_NAME = (PURPOSE_BUSINESS_FIELD, RESOURCE_USER_PROFILE, 2)

AUTHENTICATOR_TOTP_SEED = (
    PURPOSE_AUTHENTICATOR_SEED,
    RESOURCE_AUTHENTICATOR_REGISTRATION,
    1,
)

# Only these exact combinations are accepted. A frozenset cannot be changed
# while the program is running.
APPROVED_FIELDS = frozenset(
    {
        VISIT_NOTE_CONTENT,
        CLIENT_STREET_ADDRESS,
        CLIENT_POSTAL_CODE,
        CLIENT_CITY,
        CLIENT_PHONE,
        CLIENT_EMAIL,
        CLIENT_FIRST_NAME,
        CLIENT_LAST_NAME,
        VISIT_DESCRIPTION,
        EXPENSE_DESCRIPTION,
        SAVED_TRIP_START_LOCATION,
        SAVED_TRIP_DESTINATION,
        TRIP_LEG_START_LOCATION,
        TRIP_LEG_DESTINATION,
        USER_PROFILE_EMAIL,
        USER_PROFILE_DISPLAY_NAME,
        AUTHENTICATOR_TOTP_SEED,
    }
)

# The fields of version 2: the business fields of the organization-owned
# resources and the nickname. Not the user profile fields and not the
# authenticator seed, which belong to a user and not to an organization.
APPROVED_FIELDS_V2 = frozenset(
    {
        VISIT_NOTE_CONTENT,
        CLIENT_STREET_ADDRESS,
        CLIENT_POSTAL_CODE,
        CLIENT_CITY,
        CLIENT_PHONE,
        CLIENT_EMAIL,
        CLIENT_FIRST_NAME,
        CLIENT_LAST_NAME,
        CLIENT_NICKNAME,
        VISIT_DESCRIPTION,
        EXPENSE_DESCRIPTION,
        EXPENSE_RECEIPT_DETAILS,
        EXPENSE_ATTACHMENT_CONTENT,
        SAVED_TRIP_START_LOCATION,
        SAVED_TRIP_DESTINATION,
        TRIP_LEG_START_LOCATION,
        TRIP_LEG_DESTINATION,
    }
)

# The resources whose records belong to exactly one client that never
# changes: visits.client_id, trips.client_id (saved trips) are NOT NULL and
# no application path changes them; a visit note revision and a visit trip
# leg belong to one visit and so to its client. An expense has no fixed
# client: its visit_id is nullable and can be changed (update_expense).
RESOURCES_WITH_CLIENT = (
    RESOURCE_VISIT,
    RESOURCE_VISIT_NOTE_REVISION,
    RESOURCE_VISIT_TRIP_LEG,
    RESOURCE_SAVED_TRIP,
)
RESOURCES_WITHOUT_CLIENT = (RESOURCE_EXPENSE,)

# Error messages are fixed so that input values can never appear in them.
SCOPE_ID_TYPE_ERROR = "scope_id must be bytes"
DEK_ID_TYPE_ERROR = "dek_id must be bytes"
PURPOSE_ID_TYPE_ERROR = "purpose_id must be int"
RESOURCE_ID_TYPE_ERROR = "resource_id must be int"
FIELD_ID_TYPE_ERROR = "field_id must be int"
RECORD_ID_TYPE_ERROR = "record_id must be int"
REVISION_TYPE_ERROR = "revision must be int"
SCOPE_ID_VALUE_ERROR = "invalid scope_id"
DEK_ID_VALUE_ERROR = "invalid dek_id"
FIELD_VALUE_ERROR = "unsupported field context"
RECORD_ID_VALUE_ERROR = "invalid record_id"
REVISION_VALUE_ERROR = "invalid revision"
BINDING_TYPE_ERROR = "binding must be OrganizationBinding"
BINDING_VALUE_ERROR = "invalid organization binding"


@dataclass(frozen=True, kw_only=True)
class OrganizationBinding:
    """The organization values that AAD version 2 binds.

    All values come from trusted server state after authorization: the
    organization of the authorized actor, the client of the stored record, its
    profile type and, for the nickname only, the blind index. The blind index
    version is derived (1 when a blind index is given, else 0), never chosen
    by the caller. The blind index is pseudonymous personal data, so it is
    kept out of the repr.
    """

    organization_id: int
    client_id: int
    profile_type: int
    blind_index: bytes | None = dataclass_field(default=None, repr=False)

    def __post_init__(self) -> None:
        self.check_values()

    def check_values(self) -> None:
        """Raise TypeError or ValueError unless every value is acceptable.

        The rules that depend on the field are checked when the AAD is built.
        """
        _check_integer_type(self.organization_id, BINDING_TYPE_ERROR)
        if self.organization_id < MIN_NUMBER:
            raise ValueError(BINDING_VALUE_ERROR)
        if self.organization_id > MAX_NUMBER:
            raise ValueError(BINDING_VALUE_ERROR)
        _check_integer_type(self.client_id, BINDING_TYPE_ERROR)
        if self.client_id < NO_CLIENT_ID:
            raise ValueError(BINDING_VALUE_ERROR)
        if self.client_id > MAX_NUMBER:
            raise ValueError(BINDING_VALUE_ERROR)
        _check_integer_type(self.profile_type, BINDING_TYPE_ERROR)
        if self.profile_type not in PROFILE_TYPES:
            raise ValueError(BINDING_VALUE_ERROR)
        if self.blind_index is not None:
            _check_binary_id(
                self.blind_index,
                BLIND_INDEX_BYTE_LENGTH,
                BINDING_TYPE_ERROR,
                BINDING_VALUE_ERROR,
            )

    @property
    def blind_index_version(self) -> int:
        """Return the blind index version that the AAD binds."""
        if self.blind_index is None:
            return BLIND_INDEX_VERSION_NONE
        return BLIND_INDEX_VERSION_ALIAS_UNIQUE_V1


def check_organization_binding(binding: OrganizationBinding) -> None:
    """Raise an error unless the value is a complete OrganizationBinding."""
    if type(binding) is not OrganizationBinding:
        raise TypeError(BINDING_TYPE_ERROR)
    # An object can be built or changed without calling __post_init__.
    is_complete = True
    try:
        binding.check_values()
    except AttributeError:
        is_complete = False
    if not is_complete:
        raise ValueError(BINDING_VALUE_ERROR)


def build_field_aad(
    *,
    scope_id: bytes,
    purpose_id: int,
    resource_id: int,
    field_id: int,
    record_id: int,
    revision: int,
    dek_id: bytes,
) -> bytes:
    """Return the 61-byte AAD of one encrypted field value.

    All arguments are required and must be given by name, so that two values of
    the same type cannot be swapped by their position. A wrong type raises
    TypeError and an unacceptable value raises ValueError.
    """
    _check_binary_id(
        scope_id,
        SCOPE_ID_BYTE_LENGTH,
        SCOPE_ID_TYPE_ERROR,
        SCOPE_ID_VALUE_ERROR,
    )
    _check_field(purpose_id, resource_id, field_id)
    _check_number(record_id, RECORD_ID_TYPE_ERROR, RECORD_ID_VALUE_ERROR)
    _check_number(revision, REVISION_TYPE_ERROR, REVISION_VALUE_ERROR)
    _check_binary_id(
        dek_id,
        DEK_ID_BYTE_LENGTH,
        DEK_ID_TYPE_ERROR,
        DEK_ID_VALUE_ERROR,
    )

    # Binding the payload format and algorithm suite means that data cannot be
    # reinterpreted as another format or algorithm.
    return struct.pack(
        AAD_LAYOUT,
        AAD_MAGIC,
        AAD_VERSION,
        AAD_V1_PAYLOAD_FORMAT,
        AAD_V1_ALGORITHM_SUITE,
        scope_id,
        purpose_id,
        resource_id,
        field_id,
        record_id,
        revision,
        dek_id,
    )


def build_organization_field_aad(
    *,
    scope_id: bytes,
    purpose_id: int,
    resource_id: int,
    field_id: int,
    binding: OrganizationBinding,
    record_id: int,
    revision: int,
    dek_id: bytes,
) -> bytes:
    """Return the 111-byte AAD version 2 of one encrypted field value.

    All arguments are required and must be given by name. A wrong type raises
    TypeError and an unacceptable value raises ValueError. Only the fields of
    APPROVED_FIELDS_V2 are accepted, and the binding must follow the rule of
    its resource.
    """
    _check_binary_id(
        scope_id,
        SCOPE_ID_BYTE_LENGTH,
        SCOPE_ID_TYPE_ERROR,
        SCOPE_ID_VALUE_ERROR,
    )
    _check_integer_type(purpose_id, PURPOSE_ID_TYPE_ERROR)
    _check_integer_type(resource_id, RESOURCE_ID_TYPE_ERROR)
    _check_integer_type(field_id, FIELD_ID_TYPE_ERROR)
    field = (purpose_id, resource_id, field_id)
    if field not in APPROVED_FIELDS_V2:
        raise ValueError(FIELD_VALUE_ERROR)
    _check_number(record_id, RECORD_ID_TYPE_ERROR, RECORD_ID_VALUE_ERROR)
    _check_number(revision, REVISION_TYPE_ERROR, REVISION_VALUE_ERROR)
    _check_binary_id(
        dek_id,
        DEK_ID_BYTE_LENGTH,
        DEK_ID_TYPE_ERROR,
        DEK_ID_VALUE_ERROR,
    )
    check_organization_binding(binding)
    _check_binding_rules(field, binding, record_id)

    blind_index = bytes(BLIND_INDEX_BYTE_LENGTH)
    if binding.blind_index is not None:
        blind_index = binding.blind_index

    return struct.pack(
        AAD_V2_LAYOUT,
        AAD_MAGIC,
        AAD_VERSION_2,
        AAD_V2_PAYLOAD_FORMAT,
        AAD_V2_ALGORITHM_SUITE,
        scope_id,
        purpose_id,
        resource_id,
        field_id,
        binding.organization_id,
        binding.client_id,
        binding.profile_type,
        record_id,
        revision,
        binding.blind_index_version,
        blind_index,
        dek_id,
    )


def _check_binding_rules(
    field: tuple[int, int, int], binding: OrganizationBinding, record_id: int
) -> None:
    """Raise ValueError unless the binding follows the rule of its resource.

    There is no optional choice: each resource has exactly one rule.
    """
    resource_id = field[1]

    # The blind index belongs to the nickname only, and the nickname always
    # has one.
    if field == CLIENT_NICKNAME:
        if binding.blind_index is None:
            raise ValueError(BINDING_VALUE_ERROR)
    elif binding.blind_index is not None:
        raise ValueError(BINDING_VALUE_ERROR)

    if resource_id == RESOURCE_CLIENT:
        # The client is the record itself.
        if binding.client_id != record_id:
            raise ValueError(BINDING_VALUE_ERROR)
        expected_profile = PROFILE_TYPE_BUSINESS_CUSTOMER
        if field == CLIENT_NICKNAME:
            expected_profile = PROFILE_TYPE_ALIAS_CUSTOMER
        if binding.profile_type != expected_profile:
            raise ValueError(BINDING_VALUE_ERROR)
        return

    if resource_id in RESOURCES_WITH_CLIENT:
        if binding.client_id < MIN_NUMBER:
            raise ValueError(BINDING_VALUE_ERROR)
        if binding.profile_type != PROFILE_TYPE_NONE:
            raise ValueError(BINDING_VALUE_ERROR)
        return

    if resource_id in RESOURCES_WITHOUT_CLIENT:
        if binding.client_id != NO_CLIENT_ID:
            raise ValueError(BINDING_VALUE_ERROR)
        if binding.profile_type != PROFILE_TYPE_NONE:
            raise ValueError(BINDING_VALUE_ERROR)
        return

    raise ValueError(BINDING_VALUE_ERROR)


def _check_binary_id(
    value: bytes,
    byte_length: int,
    type_error: str,
    value_error: str,
) -> None:
    """Raise an error unless the value is a usable binary identifier."""
    if type(value) is not bytes:
        raise TypeError(type_error)
    # struct.pack would silently cut or pad a value of the wrong length, which
    # could make two different identifiers look the same.
    if len(value) != byte_length:
        raise ValueError(value_error)
    # An identifier of only zero bytes usually means that it was never set.
    if value == bytes(byte_length):
        raise ValueError(value_error)


def _check_integer_type(value: int, type_error: str) -> None:
    """Raise TypeError unless the value is exactly of type int."""
    # Compare the exact type. Python treats True as equal to 1, so a boolean
    # would otherwise be accepted as a number.
    if type(value) is not int:
        raise TypeError(type_error)


def _check_field(purpose_id: int, resource_id: int, field_id: int) -> None:
    """Raise an error unless the three codes form an approved field."""
    # Check the types first, because True or 1.0 would match 1 in the lookup.
    _check_integer_type(purpose_id, PURPOSE_ID_TYPE_ERROR)
    _check_integer_type(resource_id, RESOURCE_ID_TYPE_ERROR)
    _check_integer_type(field_id, FIELD_ID_TYPE_ERROR)

    if (purpose_id, resource_id, field_id) not in APPROVED_FIELDS:
        raise ValueError(FIELD_VALUE_ERROR)


def _check_number(value: int, type_error: str, value_error: str) -> None:
    """Raise an error unless the value is a positive bigint number."""
    _check_integer_type(value, type_error)
    if value < MIN_NUMBER:
        raise ValueError(value_error)
    if value > MAX_NUMBER:
        raise ValueError(value_error)
