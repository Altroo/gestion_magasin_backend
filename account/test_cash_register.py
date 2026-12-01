from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.test import APIClient

from account.models import CashRegisterSession, SellerSaleCode
from store.models import Role, Store, StoreMembership

pytestmark = pytest.mark.django_db

LOGIN = "/api/account/login/"
REFRESH = "/api/account/token_refresh/"
LOGOUT = "/api/account/cash-register/logout/"
SALE_CODE = "/api/account/sale-code/"
PROFILE = "/api/account/profil/"


def register_credentials():
    password = "test-register-password"
    register = get_user_model().objects.create_user(
        "caisse@example.com", password, is_cash_register=True
    )
    return register, {"email": register.email, "password": password}


def bearer_client(access):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    return client


def test_cash_register_login_has_no_server_timeout_and_has_only_caisse_access():
    register, credentials = register_credentials()
    with pytest.raises(IntegrityError), transaction.atomic():
        get_user_model().objects.create_user("other-caisse@example.com", None, is_cash_register=True)

    client = APIClient()
    assert client.post(LOGIN, {**credentials, "check_only": True}, format="json").status_code == 200
    assert not CashRegisterSession.objects.exists()
    login = client.post(LOGIN, credentials, format="json")
    assert login.status_code == 200, login.data
    assert login.data["user"]["is_cash_register"] is True
    assert login.data["refresh_expiration"] is None
    refresh_secret = login.data["refresh"]
    session = CashRegisterSession.objects.get(user=register)
    assert session.secret_hash != refresh_secret
    CashRegisterSession.objects.filter(pk=session.pk).update(date_created=timezone.now() - timedelta(days=500))

    refresh = client.post(REFRESH, {"refresh": refresh_secret}, format="json")
    assert refresh.status_code == 200, refresh.data
    authorized = bearer_client(refresh.data["access"])
    assert authorized.get(PROFILE).status_code == 200
    assert authorized.get("/api/stores/mine/").status_code == 200
    assert authorized.get("/api/sales/").status_code == 403
    assert authorized.post("/api/sales/", {}, format="json").status_code == 403
    assert authorized.put(SALE_CODE, {"code": "0427"}, format="json").status_code == 403

    assert client.post(LOGOUT, {"refresh": refresh_secret}, format="json").status_code == 204
    assert authorized.get(PROFILE).status_code == 401
    assert client.post(REFRESH, {"refresh": refresh_secret}, format="json").status_code == 401


def test_password_rotation_revokes_cash_register_login():
    register, credentials = register_credentials()
    login = APIClient().post(LOGIN, credentials, format="json")
    assert login.status_code == 200
    register.set_password("a-rotated-test-password")
    register.save(update_fields=["password"])
    assert bearer_client(login.data["access"]).get(PROFILE).status_code == 401
    assert APIClient().post(REFRESH, {"refresh": login.data["refresh"]}, format="json").status_code == 401


def test_only_personal_sellers_can_set_a_unique_four_digit_code():
    first = get_user_model().objects.create_user("seller-a@example.com", "test-password")
    second = get_user_model().objects.create_user("seller-b@example.com", "test-password")
    outsider = get_user_model().objects.create_user("viewer@example.com", "test-password")
    store = Store.objects.create(name="Test", code="test-register-store")
    role, _ = Role.objects.get_or_create(code=Role.Codes.VENDEUR, defaults={"name": "Vendeur", "rank": 1})
    StoreMembership.objects.create(user=first, store=store, role=role)
    StoreMembership.objects.create(user=second, store=store, role=role)

    client = APIClient()
    client.force_authenticate(outsider)
    assert client.put(SALE_CODE, {"code": "0427"}, format="json").status_code == 403
    client.force_authenticate(first)
    assert client.get(PROFILE).data["can_set_sale_code"] is True
    assert client.get(PROFILE).data["has_sale_code"] is False
    for bad_code in ("427", "42700", " 0427", "ab12"):
        assert client.put(SALE_CODE, {"code": bad_code}, format="json").status_code == 400
    assert client.put(SALE_CODE, {"code": "0427", "seller_id": second.pk}, format="json").status_code == 204
    assert client.get(PROFILE).data["has_sale_code"] is True
    assert SellerSaleCode.objects.get().seller == first
    assert SellerSaleCode.objects.get().code_hash != "0427"
    client.force_authenticate(second)
    assert client.put(SALE_CODE, {"code": "0427"}, format="json").status_code == 400
    assert client.put(SALE_CODE, {"code": "1447"}, format="json").status_code == 204
