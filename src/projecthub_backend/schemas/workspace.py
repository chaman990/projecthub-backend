import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class WorkspaceCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=150)
    description: Optional[str] = Field(None, max_length=1000)


class WorkspaceUpdateRequest(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=150)
    description: Optional[str] = Field(None, max_length=1000)
    logo_url: Optional[str] = None


class WorkspaceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    description: Optional[str] = None
    logo_url: Optional[str] = None
    owner_id: uuid.UUID
    role: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class WorkspaceMemberResponse(BaseModel):
    user_id: uuid.UUID
    full_name: str
    email: EmailStr
    avatar_url: Optional[str] = None
    role_id: uuid.UUID
    role_name: str
    status: str
    joined_at: datetime


class InviteMemberRequest(BaseModel):
    email: EmailStr
    role_name: str = Field(default="Member", description="Owner, Admin, or Member")


class InvitationResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    email: EmailStr
    role_name: str
    expires_at: datetime
    created_at: datetime
    dev_token: Optional[str] = None


class AcceptInvitationRequest(BaseModel):
    token: str


class UpdateMemberRoleRequest(BaseModel):
    role_name: str