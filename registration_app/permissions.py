from rest_framework.permissions import BasePermission


class IsStaffAdmin(BasePermission):
    """
    Allows access only to authenticated staff or superuser accounts.
    """

    message = 'Administrator authentication required.'

    def has_permission(self, request, view) -> bool:
        user = getattr(request, 'user', None)
        return bool(user and user.is_authenticated and (user.is_staff or user.is_superuser))
