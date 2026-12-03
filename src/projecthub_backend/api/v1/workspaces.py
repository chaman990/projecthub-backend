import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from projecthub_backend.api.deps import get_current_user
from projecthub_backend.core.config import settings
from projecthub_backend.core.database import get_db
from projecthub_backend.core.security import generate_opaque_token, hash_token
from projecthub_backend.models.billing import Plan, Subscription
from projecthub_backend.models.user import User
from projecthub_backend.models.workspace import (
    Permission,
    RolePermission,
    Workspace,
    WorkspaceInvitation,
    WorkspaceMembership,
    WorkspaceRole,
)
from projecthub_backend.schemas.auth import MessageResponse
from projecthub_backend.schemas.workspace import (
    AcceptInvitationRequest,
    InvitationResponse,
    InviteMemberRequest,
    UpdateMemberRoleRequest,
    WorkspaceCreateRequest,
    WorkspaceMemberResponse,
    WorkspaceResponse,
    WorkspaceUpdateRequest,
)

router = APIRouter(prefix="/workspaces", tags=["Workspaces"])


def _generate_unique_slug(db: Session, name: str) -> str:
    base_slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "workspace"
    slug = base_slug
    while db.scalar(select(Workspace).where(Workspace.slug == slug)):
        slug = f"{base_slug}-{secrets.token_hex(2)}"
    return slug


def _get_membership_and_permissions(
    db: Session, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[WorkspaceMembership, WorkspaceRole, set[str]]:
    row = db.execute(
        select(WorkspaceMembership, WorkspaceRole)
        .join(WorkspaceRole, WorkspaceMembership.role_id == WorkspaceRole.id)
        .where(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == user_id,
            WorkspaceMembership.status == "active",
        )
    ).first()

    if not row:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this workspace",
        )

    membership, role = row
    perm_names = set(
        db.scalars(
            select(Permission.name)
            .join(RolePermission, RolePermission.permission_id == Permission.id)
            .where(RolePermission.role_id == role.id)
        ).all()
    )
    return membership, role, perm_names


@router.post("", response_model=WorkspaceResponse, status_code=status.HTTP_201_CREATED)
def create_workspace(
    payload: WorkspaceCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkspaceResponse:
    owner_role = db.scalar(
        select(WorkspaceRole).where(
            WorkspaceRole.name == "Owner",
            WorkspaceRole.is_system_role.is_(True),
            WorkspaceRole.workspace_id.is_(None),
        )
    )
    if not owner_role:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="System role 'Owner' not found. Run uv run db-seed first.",
        )

    free_plan = db.scalar(
        select(Plan).where(Plan.name == "Free", Plan.is_active.is_(True))
    )
    if not free_plan:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Default 'Free' plan not found. Run uv run db-seed first.",
        )

    workspace = Workspace(
        name=payload.name.strip(),
        slug=_generate_unique_slug(db, payload.name),
        description=payload.description,
        owner_id=current_user.id,
    )
    db.add(workspace)
    db.flush()

    db.add(
        WorkspaceMembership(
            workspace_id=workspace.id,
            user_id=current_user.id,
            role_id=owner_role.id,
            status="active",
        )
    )

    db.add(
        Subscription(
            workspace_id=workspace.id,
            plan_id=free_plan.id,
            status="active",
            provider="system",
            current_period_start=datetime.now(timezone.utc),
        )
    )

    db.commit()
    db.refresh(workspace)

    res = WorkspaceResponse.model_validate(workspace)
    res.role = owner_role.name
    return res


@router.get("", response_model=list[WorkspaceResponse])
def list_my_workspaces(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[WorkspaceResponse]:
    rows = db.execute(
        select(Workspace, WorkspaceRole.name)
        .join(WorkspaceMembership, WorkspaceMembership.workspace_id == Workspace.id)
        .join(WorkspaceRole, WorkspaceMembership.role_id == WorkspaceRole.id)
        .where(
            WorkspaceMembership.user_id == current_user.id,
            WorkspaceMembership.status == "active",
        )
        .order_by(Workspace.created_at.desc())
    ).all()

    results: list[WorkspaceResponse] = []
    for workspace, role_name in rows:
        item = WorkspaceResponse.model_validate(workspace)
        item.role = role_name
        results.append(item)
    return results


@router.get("/{workspace_id}", response_model=WorkspaceResponse)
def get_workspace(
    workspace_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkspaceResponse:
    _, role, _ = _get_membership_and_permissions(db, workspace_id, current_user.id)
    workspace = db.get(Workspace, workspace_id)
    if not workspace:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found"
        )

    res = WorkspaceResponse.model_validate(workspace)
    res.role = role.name
    return res


@router.patch("/{workspace_id}", response_model=WorkspaceResponse)
def update_workspace(
    workspace_id: uuid.UUID,
    payload: WorkspaceUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkspaceResponse:
    _, role, perms = _get_membership_and_permissions(db, workspace_id, current_user.id)
    if "manage_workspace" not in perms:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing 'manage_workspace' permission",
        )

    workspace = db.get(Workspace, workspace_id)
    if not workspace:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found"
        )

    if payload.name is not None:
        workspace.name = payload.name.strip()
    if payload.description is not None:
        workspace.description = payload.description
    if payload.logo_url is not None:
        workspace.logo_url = payload.logo_url

    db.commit()
    db.refresh(workspace)

    res = WorkspaceResponse.model_validate(workspace)
    res.role = role.name
    return res


@router.delete("/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workspace(
    workspace_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    _, _, perms = _get_membership_and_permissions(db, workspace_id, current_user.id)
    if "manage_workspace" not in perms:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing 'manage_workspace' permission",
        )

    workspace = db.get(Workspace, workspace_id)
    if not workspace:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found"
        )

    db.delete(workspace)
    db.commit()


@router.get("/{workspace_id}/members", response_model=list[WorkspaceMemberResponse])
def list_workspace_members(
    workspace_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[WorkspaceMemberResponse]:
    _get_membership_and_permissions(db, workspace_id, current_user.id)

    rows = db.execute(
        select(WorkspaceMembership, User, WorkspaceRole)
        .join(User, WorkspaceMembership.user_id == User.id)
        .join(WorkspaceRole, WorkspaceMembership.role_id == WorkspaceRole.id)
        .where(WorkspaceMembership.workspace_id == workspace_id)
        .order_by(WorkspaceMembership.joined_at.asc())
    ).all()

    return [
        WorkspaceMemberResponse(
            user_id=user.id,
            full_name=user.full_name,
            email=user.email,
            avatar_url=user.avatar_url,
            role_id=role.id,
            role_name=role.name,
            status=membership.status,
            joined_at=membership.joined_at,
        )
        for membership, user, role in rows
    ]


@router.post("/{workspace_id}/invitations", response_model=InvitationResponse, status_code=status.HTTP_201_CREATED)
def invite_member(
    workspace_id: uuid.UUID,
    payload: InviteMemberRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InvitationResponse:
    _, _, perms = _get_membership_and_permissions(db, workspace_id, current_user.id)
    if "invite_member" not in perms:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing 'invite_member' permission")

    target_email = payload.email.lower()

    # Check if user is already an active member
    existing_member = db.scalar(
        select(WorkspaceMembership)
        .join(User, WorkspaceMembership.user_id == User.id)
        .where(
            WorkspaceMembership.workspace_id == workspace_id,
            User.email == target_email,
            WorkspaceMembership.status == "active",
        )
    )
    if existing_member:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="User is already a workspace member")

    role = db.scalar(
        select(WorkspaceRole).where(
            WorkspaceRole.name == payload.role_name,
            (WorkspaceRole.workspace_id == workspace_id) | (WorkspaceRole.is_system_role.is_(True)),
        )
    )
    if not role:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Role '{payload.role_name}' not found")

    raw_token = generate_opaque_token()
    expires_at = datetime.now(timezone.utc) + timedelta(days=7)

    invite = WorkspaceInvitation(
        workspace_id=workspace_id,
        invited_by=current_user.id,
        email=target_email,
        role_id=role.id,
        token_hash=hash_token(raw_token),
        expires_at=expires_at,
    )
    db.add(invite)
    db.commit()
    db.refresh(invite)

    return InvitationResponse(
        id=invite.id,
        workspace_id=invite.workspace_id,
        email=invite.email,
        role_name=role.name,
        expires_at=invite.expires_at,
        created_at=invite.created_at,
        dev_token=raw_token if settings.DEBUG else None,
    )


@router.post("/invitations/accept", response_model=WorkspaceResponse)
def accept_invitation(
    payload: AcceptInvitationRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkspaceResponse:
    now = datetime.now(timezone.utc)
    invite = db.scalar(
        select(WorkspaceInvitation).where(
            WorkspaceInvitation.token_hash == hash_token(payload.token),
            WorkspaceInvitation.accepted_at.is_(None),
            WorkspaceInvitation.expires_at > now,
        )
    )
    if not invite:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired invitation token")

    if invite.email != current_user.email.lower():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This invitation was sent to a different email address",
        )

    existing_membership = db.scalar(
        select(WorkspaceMembership).where(
            WorkspaceMembership.workspace_id == invite.workspace_id,
            WorkspaceMembership.user_id == current_user.id,
        )
    )
    if existing_membership:
        existing_membership.status = "active"
        existing_membership.role_id = invite.role_id
    else:
        db.add(
            WorkspaceMembership(
                workspace_id=invite.workspace_id,
                user_id=current_user.id,
                role_id=invite.role_id,
                status="active",
            )
        )

    invite.accepted_at = now
    db.commit()

    workspace = db.get(Workspace, invite.workspace_id)
    role = db.get(WorkspaceRole, invite.role_id)
    res = WorkspaceResponse.model_validate(workspace)
    res.role = role.name if role else None
    return res


@router.patch("/{workspace_id}/members/{member_user_id}", response_model=MessageResponse)
def update_member_role(
    workspace_id: uuid.UUID,
    member_user_id: uuid.UUID,
    payload: UpdateMemberRoleRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MessageResponse:
    _, _, perms = _get_membership_and_permissions(db, workspace_id, current_user.id)
    if "manage_roles" not in perms:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing 'manage_roles' permission")

    workspace = db.get(Workspace, workspace_id)
    if workspace and workspace.owner_id == member_user_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot change the workspace owner's role")

    membership = db.scalar(
        select(WorkspaceMembership).where(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == member_user_id,
        )
    )
    if not membership:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")

    new_role = db.scalar(
        select(WorkspaceRole).where(
            WorkspaceRole.name == payload.role_name,
            (WorkspaceRole.workspace_id == workspace_id) | (WorkspaceRole.is_system_role.is_(True)),
        )
    )
    if not new_role:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Role '{payload.role_name}' not found")

    membership.role_id = new_role.id
    db.commit()
    return MessageResponse(message=f"Member role updated to {new_role.name}")


@router.delete("/{workspace_id}/members/{member_user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_workspace_member(
    workspace_id: uuid.UUID,
    member_user_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    _, _, perms = _get_membership_and_permissions(db, workspace_id, current_user.id)
    if "invite_member" not in perms and member_user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing permission to remove members")

    workspace = db.get(Workspace, workspace_id)
    if workspace and workspace.owner_id == member_user_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Workspace owner cannot be removed")

    membership = db.scalar(
        select(WorkspaceMembership).where(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == member_user_id,
        )
    )
    if not membership:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")

    db.delete(membership)
    db.commit()
