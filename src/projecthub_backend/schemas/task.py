import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class TaskStatusResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    position: int
    color: Optional[str] = None
    is_default: bool


class TaskCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    description: Optional[str] = None
    status_id: Optional[uuid.UUID] = None
    priority: str = Field(default="medium", pattern=r"^(low|medium|high|urgent)$")
    assignee_ids: list[uuid.UUID] = Field(default_factory=list)
    due_date: Optional[datetime] = None


class TaskUpdateRequest(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=200)
    description: Optional[str] = None
    status_id: Optional[uuid.UUID] = None
    priority: Optional[str] = Field(None, pattern=r"^(low|medium|high|urgent)$")
    assignee_ids: Optional[list[uuid.UUID]] = None
    due_date: Optional[datetime] = None


class TaskMoveRequest(BaseModel):
    status_id: uuid.UUID
    prev_position: Optional[int] = None
    next_position: Optional[int] = None


class TaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    status_id: uuid.UUID
    title: str
    description: Optional[str] = None
    priority: str
    position: int
    created_by: uuid.UUID
    due_date: Optional[datetime] = None
    assignee_ids: list[uuid.UUID] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
