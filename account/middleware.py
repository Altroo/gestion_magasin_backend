import re

from django.http import JsonResponse
from django.utils.translation import gettext as _


class PointageOnlyAccessMiddleware:
    allowed_prefixes = (
        "/api/ai/v1/",  # Adapter independently enforces attendance-only capabilities.
        "/api/pointage/",
        "/api/attendance/",
    )
    allowed_exact = {
        ("GET", "/api/account/profil/"),
        ("PATCH", "/api/account/profil/"),
        ("PUT", "/api/account/password_change/"),
        ("POST", "/api/account/logout/"),
        ("POST", "/api/account/token_refresh/"),
        ("POST", "/api/account/token_verify/"),
        ("GET", "/api/stores/mine/"),
    }
    register_paths = {
        ("GET", "/api/account/profil/"),
        ("GET", "/api/stores/mine/"),
        ("GET", "/api/catalog/products/scan/"),
        ("GET", "/api/sales/payment-modes/"),
        ("GET", "/api/sales/checkout/"),
        ("POST", "/api/sales/checkout/"),
        ("GET", "/api/sales/cashiers/"),
        ("POST", "/api/sales/cashiers/"),
        ("POST", "/api/sales/cashiers/unlock/"),
        ("GET", "/api/ws/maintenance/"),
        ("GET", "/api/ws/changelog/"),
        ("POST", "/api/account/token_refresh/"),
        ("POST", "/api/account/cash-register/logout/"),
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.path.startswith("/api/") or request.method == "OPTIONS":
            return self.get_response(request)
        user = self._get_authenticated_user(request)
        if getattr(user, "is_cash_register", False) and not self._register_is_allowed(request):
            return self._denied(_("Ce compte est réservé à la caisse."))
        if getattr(user, "pointage_only", False) and not self._is_allowed(request):
            return self._denied(_("Ce compte est limité au pointage uniquement."))
        return self.get_response(request)

    @staticmethod
    def _denied(message):
        return JsonResponse(
            {"status_code": 403, "message": _("Accès refusé"), "details": {"error": message}},
            status=403,
        )

    def _register_is_allowed(self, request):
        return (request.method, request.path) in self.register_paths or (
            request.method == "GET" and re.fullmatch(r"/api/stores/[0-9]+/logo/", request.path)
        ) or (
            request.method == "POST" and re.fullmatch(r"/api/sales/cashiers/[0-9]+/send-code/", request.path)
        )

    def _is_allowed(self, request):
        if request.path.startswith(self.allowed_prefixes):
            return True
        return (request.method, request.path) in self.allowed_exact

    @staticmethod
    def _get_authenticated_user(request):
        user = getattr(request, "user", None)
        if user and user.is_authenticated and not request.headers.get("Authorization"):
            return user
        try:
            from dj_rest_auth.jwt_auth import JWTAuthentication

            result = JWTAuthentication().authenticate(request)
        except Exception:
            return None
        return result[0] if result else None
