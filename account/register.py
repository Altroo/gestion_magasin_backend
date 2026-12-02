import hashlib
import secrets

from dj_rest_auth.jwt_auth import JWTAuthentication
from django.core.exceptions import ValidationError
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.debug import sensitive_variables
from rest_framework.exceptions import NotAuthenticated
from rest_framework_simplejwt.tokens import AccessToken

from .models import CashRegisterSession


REGISTER_SESSION_PREFIX = "caisse_"
REGISTER_SESSION_CLAIM = "cash_register_session"
SALE_BADGE_DIGITS = 24


def _session_hash(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


def _fingerprint_matches(session, user):
    return constant_time_compare(session.password_fingerprint, user.get_session_auth_hash())


def _register_access(session, user):
    access = AccessToken.for_user(user)
    access[REGISTER_SESSION_CLAIM] = str(session.pk)
    return {"access": str(access), "access_expiration": (access.current_time + access.lifetime).isoformat()}


@sensitive_variables("secret")
def start_register_session(user):
    secret = REGISTER_SESSION_PREFIX + secrets.token_urlsafe(32)
    session = CashRegisterSession.objects.create(
        user=user, secret_hash=_session_hash(secret), password_fingerprint=user.get_session_auth_hash()
    )
    return {**_register_access(session, user), "refresh": secret, "refresh_expiration": None}


@sensitive_variables("secret")
def refresh_register_session(secret):
    session = (
        CashRegisterSession.objects.select_related("user")
        .filter(secret_hash=_session_hash(secret), user__is_active=True, user__is_cash_register=True)
        .first()
    )
    if session is None or not _fingerprint_matches(session, session.user):
        raise NotAuthenticated("Session caisse révoquée.")
    return _register_access(session, session.user)


@sensitive_variables("secret")
def revoke_register_session(secret):
    if isinstance(secret, str) and secret.startswith(REGISTER_SESSION_PREFIX):
        CashRegisterSession.objects.filter(secret_hash=_session_hash(secret)).delete()


class RegisterJWTAuthentication(JWTAuthentication):
    def get_user(self, validated_token):
        user = super().get_user(validated_token)
        if user.is_cashier_profile:
            raise NotAuthenticated("Ce profil caissier utilise uniquement un code de vente.")
        session_id = validated_token.get(REGISTER_SESSION_CLAIM)
        if not user.is_cash_register and not session_id:
            return user
        if user.is_cash_register and session_id:
            try:
                session = CashRegisterSession.objects.filter(pk=session_id, user=user).first()
            except ValidationError:
                session = None
            if session and _fingerprint_matches(session, user):
                return user
        raise NotAuthenticated("Session caisse révoquée.")


@sensitive_variables("code")
def sale_code_hash(code):
    return salted_hmac("gestion-magasin.seller-sale-code", code, algorithm="sha256").hexdigest()


@sensitive_variables("code")
def sale_badge_hash(code):
    return salted_hmac("gestion-magasin.seller-badge", code, algorithm="sha256").hexdigest()
