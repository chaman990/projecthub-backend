import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from projecthub_backend.api.deps import get_current_user
from projecthub_backend.api.v1.workspaces import _get_membership_and_permissions
from projecthub_backend.core.database import get_db
from projecthub_backend.models.billing import Plan, Subscription
from projecthub_backend.models.project import Project, ProjectMember
from projecthub_backend.models.task import Task, TaskStatus
from projecthub_backend.models.user import User
from projecthub_backend.schemas.project import (
    ProjectCreateRequest,
    ProjectResponse,
    ProjectUpdateRequest,
    UpcomingDeadlineItem,
    WorkspaceDashboardStats,
)

router = APIRouter(tags=["Projects"])

DEFAULT_COLUMNS = [
    ("To Do", "#64748B", True),
    ("In Progress", "#2563EB", False),
    ("In Review", "#D97706", False),
    ("Done", "#10B981", False),
]


@router.post(
    "/workspaces/{workspace_id}/projects",
    response_model=ProjectResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_project(
    workspace_id: uuid.UUID,
    payload: ProjectCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProjectResponse:
    _, _, perms = _get_membership_and_permissions(db, workspace_id, current_user.id)
    if "create_project" not in perms:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing 'create_project' permission",
        )

    plan = db.scalar(
        select(Plan)
        .join(Subscription, Subscription.plan_id == Plan.id)
        .where(Subscription.workspace_id == workspace_id, Subscription.status == "active")
    )
    if plan and plan.max_projects is not None:
        current_count = db.scalar(
            select(func.count(Project.id)).where(
                Project.workspace_id == workspace_id, Project.status != "archived"
            )
        )
        if (current_count or 0) >= plan.max_projects:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Plan limit reached ({plan.max_projects} projects max).",
            )

    project = Project(
        workspace_id=workspace_id,
        name=payload.name.strip(),
        description=payload.description,
        status=payload.status,
        priority=payload.priority,
        start_date=payload.start_date,
        due_date=payload.due_date,
        created_by=current_user.id,
    )
    db.add(project)
    db.flush()

    db.add(
        ProjectMember(
            project_id=project.id,
            user_id=current_user.id,
            added_by=current_user.id,
        )
    )

    for idx, (col_name, col_color, is_def) in enumerate(DEFAULT_COLUMNS):
        db.add(
            TaskStatus(
                project_id=project.id,
                name=col_name,
                position=(idx + 1) * 1000,
                color=col_color,
                is_default=is_def,
            )
        )

    db.commit()
    db.refresh(project)
    return ProjectResponse.model_validate(project)


@router.get("/workspaces/{workspace_id}/projects", response_model=list[ProjectResponse])
def list_workspace_projects(
    workspace_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ProjectResponse]:
    _get_membership_and_permissions(db, workspace_id, current_user.id)

    projects = db.scalars(
        select(Project)
        .where(Project.workspace_id == workspace_id)
        .order_by(Project.created_at.desc())
    ).all()
    return [ProjectResponse.model_validate(p) for p in projects]


@router.get("/projects/{project_id}", response_model=ProjectResponse)
def get_project(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProjectResponse:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

    _get_membership_and_permissions(db, project.workspace_id, current_user.id)
    return ProjectResponse.model_validate(project)


@router.patch("/projects/{project_id}", response_model=ProjectResponse)
def update_project(
    project_id: uuid.UUID,
    payload: ProjectUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProjectResponse:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

    _, _, perms = _get_membership_and_permissions(db, project.workspace_id, current_user.id)
    if "edit_project" not in perms:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing 'edit_project' permission")

    for field in ("name", "description", "status", "priority", "start_date", "due_date"):
        val = getattr(payload, field)
        if val is not None:
            setattr(project, field, val.strip() if isinstance(val, str) else val)

    db.commit()
    db.refresh(project)
    return ProjectResponse.model_validate(project)


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

    _, _, perms = _get_membership_and_permissions(db, project.workspace_id, current_user.id)
    if "delete_project" not in perms:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing 'delete_project' permission")

    db.delete(project)
    db.commit()


@router.get("/workspaces/{workspace_id}/dashboard-stats", response_model=WorkspaceDashboardStats)
def get_workspace_dashboard_stats(
    workspace_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkspaceDashboardStats:
    _get_membership_and_permissions(db, workspace_id, current_user.id)
    now = datetime.now(timezone.utc)

    total_projects = db.scalar(
        select(func.count(Project.id)).where(
            Project.workspace_id == workspace_id, Project.status != "archived"
        )
    ) or 0

    total_tasks = db.scalar(
        select(func.count(Task.id))
        .join(Project, Task.project_id == Project.id)
        .where(Project.workspace_id == workspace_id)
    ) or 0

    completed_tasks = db.scalar(
        select(func.count(Task.id))
        .join(Project, Task.project_id == Project.id)
        .join(TaskStatus, Task.status_id == TaskStatus.id)
        .where(Project.workspace_id == workspace_id, TaskStatus.name == "Done")
    ) or 0

    overdue_tasks = db.scalar(
        select(func.count(Task.id))
        .join(Project, Task.project_id == Project.id)
        .join(TaskStatus, Task.status_id == TaskStatus.id)
        .where(
            Project.workspace_id == workspace_id,
            TaskStatus.name != "Done",
            Task.due_date.is_not(None),
            Task.due_date < now,
        )
    ) or 0

    return WorkspaceDashboardStats(
        total_projects=total_projects,
        total_tasks=total_tasks,
        completed_tasks=completed_tasks,
        overdue_tasks=overdue_tasks,
    )


@router.get("/workspaces/{workspace_id}/upcoming-deadlines", response_model=list[UpcomingDeadlineItem])
def get_upcoming_deadlines(
    workspace_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[UpcomingDeadlineItem]:
    _get_membership_and_permissions(db, workspace_id, current_user.id)

    rows = db.execute(
        select(Task, Project.name)
        .join(Project, Task.project_id == Project.id)
        .join(TaskStatus, Task.status_id == TaskStatus.id)
        .where(
            Project.workspace_id == workspace_id,
            TaskStatus.name != "Done",
            Task.due_date.is_not(None),
        )
        .order_by(Task.due_date.asc())
        .limit(5)
    ).all()

    return [
        UpcomingDeadlineItem(
            task_id=task.id,
            project_id=task.project_id,
            project_name=project_name,
            title=task.title,
            priority=task.priority,
            due_date=task.due_date,
        )
        for task, project_name in rows
    ]