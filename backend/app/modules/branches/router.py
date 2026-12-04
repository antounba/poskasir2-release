"""Branch management routes."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import AuthenticatedPrincipal, get_current_user, require_admin, verify_api_key
from app.modules.branches.schemas import BranchCreate, BranchUpdate
from app.modules.branches.service import create_branch, delete_branch, list_branches, update_branch

router = APIRouter(prefix="/branches", tags=["Branches"], dependencies=[Depends(verify_api_key)])


@router.get("")
def get_branches(
    current_user: AuthenticatedPrincipal = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List available branches (admins see all; cashiers see their assigned branch)."""
    branches = list_branches(db)
    if not current_user.is_admin:
        branches = [b for b in branches if b["id"] == current_user.branch_id]
    return {"success": True, "data": branches}


@router.post("")
def post_branch(
    body: BranchCreate,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    data = create_branch(db, body.model_dump(), current_user.id)
    return {"success": True, "message": "Cabang berhasil ditambahkan!", "data": data}


@router.put("/{branch_id}")
def put_branch(
    branch_id: int,
    body: BranchUpdate,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    data = update_branch(db, branch_id, body.model_dump(exclude_unset=True), current_user.id)
    return {"success": True, "message": "Cabang berhasil diperbarui!", "data": data}


@router.delete("/{branch_id}")
def remove_branch(
    branch_id: int,
    current_user: AuthenticatedPrincipal = Depends(require_admin),
    db: Session = Depends(get_db),
):
    delete_branch(db, branch_id, current_user.id)
    return {"success": True, "message": "Cabang berhasil dihapus!"}
