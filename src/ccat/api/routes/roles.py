"""Role-permission overview routes (admin only)."""

from fastapi import APIRouter, Depends

from ccat.api.auth import require_roles, role_permissions
from ccat.api.dto import RolePermissionsView

router = APIRouter(
    prefix="/roles",
    tags=["roles"],
    dependencies=[Depends(require_roles("admin"))],
)


@router.get("/permissions", response_model=list[RolePermissionsView])
async def list_role_permissions() -> list[RolePermissionsView]:
    """List each role's granted features (admin only).

    Returns:
        One entry per role, in the fixed role order.
    """
    return [
        RolePermissionsView(role=role, features=features)
        for role, features in role_permissions().items()
    ]


__all__ = ["router"]
