"""Request and response models of the member invitations (SEC-V1-04, P4).

The invitations of an organization are managed by an admin of that
organization. A body has no field that names an organization, an inviter or a
status: the organization comes from the selected organization of the session
(the X-Organization-Id header, checked by the service), and the inviter is the
admin of the session. The token of an invitation never appears in a response:
it is sent by email only.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

MAX_EMAIL_LENGTH = 254


class InvitationCreate(BaseModel):
    # Only these fields. Types are not converted. The service validates the
    # address and the role again.
    model_config = ConfigDict(extra="forbid", strict=True)

    email: str = Field(min_length=1, max_length=MAX_EMAIL_LENGTH)
    role: Literal["admin", "worker"]


class InvitationIssueResponse(BaseModel):
    # The answer of an issue and of a resend. It does not say whether the mail
    # was delivered, and it does not depend on whether the address has an
    # account.
    invitation_id: int
    status: str


class InvitationItem(BaseModel):
    # One invitation of the own organization. No token and no digest.
    id: int
    email: str
    role: str
    status: str
    issued_at: datetime
    expires_at: datetime
