from pydantic import BaseModel


class OrganizationResponse(BaseModel):
    # The only organization fields the API returns.
    id: int
    name: str
    industry: str
    is_active: bool
