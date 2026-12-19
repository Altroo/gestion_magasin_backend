from collections.abc import Iterable

from django.core.exceptions import PermissionDenied
from django.utils.translation import gettext_lazy as _
from rest_framework import permissions

from store.models import Role, Store, StoreMembership


WRITE_ROLES = {
    Role.Codes.DIRECTION,
    Role.Codes.RESPONSABLE,
    Role.Codes.VENDEUR,
}
MANAGEMENT_ROLES = {Role.Codes.DIRECTION, Role.Codes.RESPONSABLE}


def cash_register_stores():
    return Store.objects.filter(is_active=True, is_global_stock=False).exclude(code="mbr-south")


def cashier_management_stores(user):
    if not (user.is_authenticated and user.is_staff):
        return Store.objects.none()
    stores = cash_register_stores() | Store.objects.filter(code="mbr-south", is_global_stock=True, is_active=True)
    if user.is_superuser:
        return stores
    return stores.filter(
        memberships__user=user,
        memberships__is_active=True,
        memberships__role__code__in=MANAGEMENT_ROLES,
    )


def seller_memberships(*, include_mbr_south=False):
    stores = cash_register_stores()
    if include_mbr_south:
        stores = stores | Store.objects.filter(code="mbr-south", is_global_stock=True, is_active=True)
    return StoreMembership.objects.filter(
        is_active=True, store__in=stores,
        role__code=Role.Codes.VENDEUR, user__is_active=True,
        user__is_cash_register=False, user__pointage_only=False,
    )


def _role_values(roles: Iterable[str] | None) -> set[str] | None:
    if roles is None:
        return None
    return {str(role) for role in roles}


def user_store_ids(user, roles: Iterable[str] | None = None) -> list[int]:
    if not user or not user.is_authenticated:
        return []
    if (user.is_staff and roles is None) or getattr(user, "pointage_only", False):
        return list(Store.objects.filter(is_active=True).values_list("id", flat=True))

    qs = StoreMembership.objects.filter(user=user, is_active=True, store__is_active=True)
    role_values = _role_values(roles)
    if role_values:
        qs = qs.filter(role__code__in=role_values)
    return list(qs.values_list("store_id", flat=True))


def user_has_store_access(user, store_id: int, roles: Iterable[str] | None = None) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.is_cash_register:
        return (not roles or Role.Codes.VENDEUR in roles) and cash_register_stores().filter(pk=store_id).exists()
    if user.is_staff or getattr(user, "pointage_only", False):
        return Store.objects.filter(pk=store_id, is_active=True).exists()
    role_values = _role_values(roles)
    qs = StoreMembership.objects.filter(
        user=user,
        store_id=store_id,
        is_active=True,
        store__is_active=True,
    )
    if role_values:
        qs = qs.filter(role__code__in=role_values)
    return qs.exists()


def user_has_store_role(user, store_id: int, role: str) -> bool:
    if not user or not user.is_authenticated or getattr(user, "pointage_only", False):
        return False
    if user.is_staff:
        return Store.objects.filter(pk=store_id, is_active=True).exists()
    return StoreMembership.objects.filter(
        user=user, store_id=store_id, role__code=role,
        is_active=True, store__is_active=True,
    ).exists()


def get_store_from_request(request, roles: Iterable[str] | None = None) -> Store:
    raw_store_id = (
        request.query_params.get("store")
        or request.query_params.get("store_id")
        or request.data.get("store")
        or request.data.get("store_id")
    )

    if raw_store_id:
        try:
            store_id = int(raw_store_id)
        except (TypeError, ValueError):
            raise PermissionDenied("Magasin invalide.")
        if not user_has_store_access(request.user, store_id, roles=roles):
            raise PermissionDenied("Vous n'avez pas accès à ce magasin.")
        return Store.objects.get(pk=store_id, is_active=True)

    if request.user.is_cash_register:
        store = cash_register_stores().order_by("name").first()
    elif request.user.is_staff:
        store = Store.objects.filter(is_active=True).order_by("name").first()
    else:
        membership = (
            StoreMembership.objects.filter(
                user=request.user, is_active=True, store__is_active=True
            )
            .select_related("store")
            .order_by("store__name")
            .first()
        )
        store = membership.store if membership else None

    if not store:
        raise PermissionDenied("Aucun magasin autorisé pour cet utilisateur.")
    if roles and not user_has_store_access(request.user, store.pk, roles=roles):
        raise PermissionDenied("Rôle insuffisant pour ce magasin.")
    return store


def get_global_stock_store_from_request(
    request,
    roles: Iterable[str] | None = None,
) -> Store:
    if getattr(request.user, "pointage_only", False) and not request.user.is_staff:
        raise PermissionDenied(_("Accès au stock MBR SOUTH refusé."))
    raw_store_id = (
        request.query_params.get("store")
        or request.query_params.get("store_id")
        or request.data.get("store")
        or request.data.get("store_id")
    )

    if raw_store_id:
        store = get_store_from_request(request, roles=roles)
        if store.code != "mbr-south" or not store.is_global_stock:
            raise PermissionDenied(_("Les entrées de stock doivent utiliser MBR SOUTH."))
        return store

    store = Store.objects.filter(code="mbr-south", is_global_stock=True, is_active=True).first()
    if not store:
        raise PermissionDenied(_("Le stock MBR n'est pas configuré."))
    if not user_has_store_access(request.user, store.pk, roles=roles):
        raise PermissionDenied(_("Vous n'avez pas accès au stock MBR."))
    return store


class StoreAccessPermission(permissions.BasePermission):
    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated)
