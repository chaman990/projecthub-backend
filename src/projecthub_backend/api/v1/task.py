import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from projecthub_backend.api.deps import get_current_user
from projecthub_backend.api.v1.workspaces import _get_membership_and_permissions
from projecthub_backend.core.database import get_db
from projecthub_backend.models.project import Project
from projecthub_backend.models.task import Task, TaskAssignee, TaskStatus
from projecthub_backend.models.user import User
from projecthub_backend.models.workspace import WorkspaceMembership
from projecthub_backend.schemas.task import (
    TaskCreateRequest,
    TaskMoveRequest,
    TaskResponse,
    TaskStatusResponse,
    TaskUpdateRequest,
)

router = APIRouter(tags=["Tasks"])


def _get_project_and_perms(
    db: Session, project_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[Project, set[str]]:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    _, _, perms = _get_membership_and_permissions(db, project.workspace_id, user_id)
    return project, perms


def _serialize_task(db: Session, task: Task) -> TaskResponse:
    assignee_ids = list(
        db.scalars(select(TaskAssignee.user_id).where(TaskAssignee.task_id == task.id)).all()
    )
    res = TaskResponse.model_validate(task)
    res.assignee_ids = assignee_ids
    return res


@router.get("/projects/{project_id}/statuses", response_model=list[TaskStatusResponse])
def list_project_statuses(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[TaskStatusResponse]:
    _get_project_and_perms(db, project_id, current_user.id)
    statuses = db.scalars(
        select(TaskStatus)
        .where(TaskStatus.project_id == project_id)
        .order_by(TaskStatus.position.asc())
    ).all()
    return [TaskStatusResponse.model_validate(s) for s in statuses]


@router.post(
    "/projects/{project_id}/tasks",
    response_model=TaskResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_task(
    project_id: uuid.UUID,
    payload: TaskCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TaskResponse:
    project, perms = _get_project_and_perms(db, project_id, current_user.id)
    if "create_task" not in perms:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing 'create_task' permission")

    target_status_id = payload.status_id
    if not target_status_id:
        default_status = db.scalar(
            select(TaskStatus)
            .where(TaskStatus.project_id == project.id)
            .order_by(TaskStatus.is_default.desc(), TaskStatus.position.asc())
        )
        if not default_status:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Project has no Kanban columns")
        target_status_id = default_status.id
    else:
        status_obj = db.get(TaskStatus, target_status_id)
        if not status_obj or status_obj.project_id != project.id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid status_id for project")

    max_pos = db.scalar(
        select(func.max(Task.position)).where(
            Task.project_id == project.id, Task.status_id == target_status_id
        )
    )
    next_position = (max_pos + 1000) if max_pos is not None else 1000

    task = Task(
        project_id=project.id,
        status_id=target_status_id,
        title=payload.title.strip(),
        description=payload.description,
        priority=payload.priority,
        created_by=current_user.id,
        due_date=payload.due_date,
        position=next_position,
    )
    db.add(task)
    db.flush()

    for uid in set(payload.assignee_ids):
        db.add(
            TaskAssignee(
                task_id=task.id,
                user_id=uid,
                assigned_by=current_user.id,
            )
        )

    db.commit()
    db.refresh(task)
    return _serialize_task(db, task)


@router.get("/projects/{project_id}/tasks", response_model=list[TaskResponse])
def list_project_tasks(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[TaskResponse]:
    _get_project_and_perms(db, project_id, current_user.id)

    tasks = db.scalars(
        select(Task)
        .where(Task.project_id == project_id)
        .order_by(Task.position.asc(), Task.created_at.asc())
    ).all()
    return [_serialize_task(db, t) for t in tasks]


@router.patch("/tasks/{task_id}", response_model=TaskResponse)
def update_task(
    task_id: uuid.UUID,
    payload: TaskUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TaskResponse:
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")

    _, perms = _get_project_and_perms(db, task.project_id, current_user.id)
    if "edit_task" not in perms:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing 'edit_task' permission")

    if payload.title is not None:
        task.title = payload.title.strip()
    if payload.description is not None:
        task.description = payload.description
    if payload.priority is not None:
        task.priority = payload.priority
    if payload.due_date is not None:
        task.due_date = payload.due_date
    if payload.status_id is not None:
        status_obj = db.get(TaskStatus, payload.status_id)
        if not status_obj or status_obj.project_id != task.project_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid status_id")
        task.status_id = payload.status_id

    if payload.assignee_ids is not None:
        db.execute(delete(TaskAssignee).where(TaskAssignee.task_id == task.id))
        for uid in set(payload.assignee_ids):
            db.add(
                TaskAssignee(
                    task_id=task.id,
                    user_id=uid,
                    assigned_by=current_user.id,
                )
            )

    db.commit()
    db.refresh(task)
    return _serialize_task(db, task)


@router.patch("/tasks/{task_id}/move", response_model=TaskResponse)
def move_task_card(
    task_id: uuid.UUID,
    payload: TaskMoveRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TaskResponse:
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")

    _, perms = _get_project_and_perms(db, task.project_id, current_user.id)
    if "edit_task" not in perms:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing 'edit_task' permission")

    status_obj = db.get(TaskStatus, payload.status_id)
    if not status_obj or status_obj.project_id != task.project_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid status_id")

    if payload.prev_position is not None and payload.next_position is not None:
        new_pos = (payload.prev_position + payload.next_position) // 2
    elif payload.prev_position is not None:
        new_pos = payload.prev_position + 1000
    elif payload.next_position is not None:
        new_pos = payload.next_position // 2
    else:
        max_pos = db.scalar(
            select(func.max(Task.position)).where(
                Task.project_id == task.project_id, Task.status_id == payload.status_id
            )
        )
        new_pos = (max_pos + 1000) if max_pos is not None else 1000

    task.status_id = payload.status_id
    task.position = new_pos
    db.commit()
    db.refresh(task)
    return _serialize_task(db, task)


@router.delete("/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task(
    task_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    task = db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")

    _, perms = _get_project_and_perms(db, task.project_id, current_user.id)
    if "delete_task" not in perms:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing 'delete_task' permission")

    db.delete(task)
    db.commit()


def _validate_workspace_assignees(db: Session, workspace_id: uuid.UUID, assignee_ids: list[uuid.UUID]) -> None:
    if not assignee_ids:
        return
    valid_ids = set(
        db.scalars(
            select(WorkspaceMembership.user_id).where(
                WorkspaceMembership.workspace_id == workspace_id,
                WorkspaceMembership.user_id.in_(assignee_ids),
                WorkspaceMembership.status == "active",
            )
        ).all()
    )
    invalid = set(assignee_ids) - valid_ids
    if invalid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="One or more assignees are not active members of this workspace",
        )