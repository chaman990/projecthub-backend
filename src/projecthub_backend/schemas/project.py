import uuid
from datetime import date, datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class ProjectCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=150)
    description: Optional[str] = Field(None, max_length=2000)
    status: str = Field(default="active", pattern=r"^(active|archived|completed)$")
    priority: str = Field(default="medium", pattern=r"^(low|medium|high|urgent)$")
    start_date: Optional[date] = None
    due_date: Optional[date] = None


class ProjectUpdateRequest(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=150)
    description: Optional[str] = Field(None, max_length=2000)
    status: Optional[str] = Field(None, pattern=r"^(active|archived|completed)$")
    priority: Optional[str] = Field(None, pattern=r"^(low|medium|high|urgent)$")
    start_date: Optional[date] = None
    due_date: Optional[date] = None


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    description: Optional[str] = None
    status: str
    priority: str
    start_date: Optional[date] = None
    due_date: Optional[date] = None
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class WorkspaceDashboardStats(BaseModel):
    total_projects: int
    total_tasks: int
    completed_tasks: int
    overdue_tasks: int

    
class UpcomingDeadlineItem(BaseModel):
    task_id: uuid.UUID
    project_id: uuid.UUID
    project_name: str
    title: str
    priority: str
    due_date: datetime
