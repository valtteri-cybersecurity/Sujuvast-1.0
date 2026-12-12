"""Request and response models of the organization provisioning (SEC-V1-04).

A signed-in person with the platform permission "organization-provisioning" and
a fresh step-up proof founds an organization and becomes its first admin. The
body has no field that names a user: the founder is the user of the session. The
request key makes the request repeatable: the same key with the same name and
industry gives the same organization and writes nothing.
"""

from typing import Literal

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

# The same limit as the organization name column (see the organizations
# migration). The service validates the name again.
MAX_ORGANIZATION_NAME_LENGTH = 200
# A UUID in its text form: 36 characters. The service parses it.
REQUEST_KEY_LENGTH = 36


class OrganizationProvision(BaseModel):
    # Only these fields. Types are not converted.
    model_config = ConfigDict(extra="forbid", strict=True)

    request_key: str = Field(min_length=REQUEST_KEY_LENGTH, max_length=REQUEST_KEY_LENGTH)
    name: str = Field(min_length=1, max_length=MAX_ORGANIZATION_NAME_LENGTH)
    industry: Literal["home_assistance", "cleaning", "other"]


class OrganizationProvisionResponse(BaseModel):
    organization_id: int
