from pydantic import BaseModel


class OrganizationResponse(BaseModel):
    # The only organization fields the API returns.
    id: int
    name: str
    industry: str
    is_active: bool


class MembershipItem(BaseModel):
    # One active membership of the signed-in person: the organization to select
    # with X-Organization-Id, its name and industry, and the role of the person
    # in it. Nothing about other members.
    id: int
    name: str
    industry: str
    role: str
