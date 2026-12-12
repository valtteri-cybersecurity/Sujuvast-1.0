from pydantic import BaseModel, ConfigDict


# The only customer data of Sujuvast 1.0. No schema here has a field for a
# real name, contact data, an address or a location (PRIV-PROF-004), and
# unknown fields are rejected. The nickname rules are checked by the service.


class AliasClientResponse(BaseModel):
    id: int
    nickname: str
    archived: bool


class AliasClientWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nickname: str


class AliasClientCreateResponse(BaseModel):
    id: int
