from decimal import Decimal
import re

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import caches
from django.core import mail
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from account.models import SellerSaleCode
from account.register import sale_code_hash, start_register_session
from catalog.models import Category, Product
from notification.models import Notification
from notification.tasks import notify_low_stock_if_needed
from sales.models import (
    PaymentMode,
    Promotion,
    PromotionLine,
    Sale,
    SaleLine,
    SalePromotionLine,
)
from stock.models import StockBalance, StockMovement
from store.models import Role, Store, StoreMembership

pytestmark = pytest.mark.django_db

User = get_user_model()


def create_user(email="seller@example.com"):
    return User.objects.create_user(email=email, password="securepass123")


def create_store_setup(user, role_code=Role.Codes.VENDEUR):
    role, _ = Role.objects.get_or_create(
        code=role_code,
        defaults={"name": role_code.title(), "rank": 1},
    )
    store, _ = Store.objects.get_or_create(
        code="mbr-test",
        defaults={"name": "MBR TEST", "is_active": True},
    )
    StoreMembership.objects.get_or_create(user=user, store=store, role=role)
    PaymentMode.objects.get_or_create(code="cash", defaults={"name": "Espèces"})
    category, _ = Category.objects.get_or_create(
        code="1", defaults={"name": "Famille 1"}
    )
    product = Product.objects.create(
        reference="ART-001",
        barcode="ART-001",
        name="Article test",
        category=category,
        purchase_price=Decimal("10.00"),
        counter_price=Decimal("25.00"),
        default_stock_alert=Decimal("2.000"),
    )
    StockBalance.objects.create(
        store=store,
        product=product,
        quantity=Decimal("3.000"),
        min_stock=Decimal("2.000"),
        average_cost=Decimal("10.00"),
    )
    return store, product


def authenticated_client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def test_confirm_sale_reduces_stock_and_creates_audit_rows():
    user = create_user()
    store, product = create_store_setup(user)
    client = authenticated_client(user)

    response = client.post(
        "/api/sales/",
        {
            "store": store.pk,
            "payment_mode_code": "cash",
            "lines": [{"product": product.pk, "quantity": "1", "unit_price": "25.00"}],
            "idempotency_key": "sale-001",
        },
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED
    sale = Sale.objects.get(id=response.data["id"])
    assert sale.total == Decimal("25.00")
    assert SaleLine.objects.filter(
        sale=sale, product=product, quantity=Decimal("1.000")
    ).exists()

    balance = StockBalance.objects.get(store=store, product=product)
    assert balance.quantity == Decimal("2.000")
    assert StockMovement.objects.filter(
        store=store,
        product=product,
        movement_type=StockMovement.Types.SALE,
        quantity=Decimal("-1.000"),
        source_id=sale.pk,
    ).exists()


def test_checkout_lists_eligible_sellers_and_records_the_selected_seller():
    setup_seller = create_user()
    store, product = create_store_setup(setup_seller)
    register = User.objects.create_user(email="caisse@example.com", password="securepass123", is_cash_register=True)
    seller = User.objects.create_user(email="colleague@example.com", password="colleague-pass")
    role = Role.objects.get(code=Role.Codes.VENDEUR)
    StoreMembership.objects.create(user=seller, store=store, role=role)
    outsider = create_user("other-store@example.com")
    inactive = create_user("inactive@example.com")
    StoreMembership.objects.create(user=inactive, store=store, role=role, is_active=False)
    sso_only = User.objects.create_user(email="sso@example.com", password=None)
    StoreMembership.objects.create(user=sso_only, store=store, role=role)
    client = authenticated_client(register)
    url = "/api/sales/checkout/"
    caches["checkout"].clear()
    assert authenticated_client(seller).put("/api/account/sale-code/", {"code": "0427"}, format="json").status_code == 204

    options = client.get(url, {"store": store.pk})
    assert options.status_code == 200
    assert {item["id"]: item["has_sale_code"] for item in options.data} == {
        setup_seller.pk: False, seller.pk: True, sso_only.pk: False,
    }
    assert all(set(item) == {"id", "name", "has_sale_code"} for item in options.data)
    assert authenticated_client(outsider).get(url, {"store": store.pk}).status_code == 403

    payload = {
        "store": store.pk,
        "lines": [{"product": product.pk, "quantity": "1"}],
        "idempotency_key": "checkout-retry",
        "seller_id": seller.pk,
    }
    assert client.post(url, payload, format="json").status_code == 400
    assert client.post(url, {**payload, "code": "4321"}, format="json").status_code == 400
    assert client.post(
        url, {**payload, "seller_id": outsider.pk, "code": "0427"}, format="json"
    ).status_code == 403
    assert client.post(url, {**payload, "seller_id": setup_seller.pk, "code": "0427"}, format="json").status_code == 400
    assert not Sale.objects.exists()

    valid_payload = {**payload, "code": "0427"}
    response = client.post(url, valid_payload, format="json")
    assert response.status_code == 201
    assert response.data["seller"] == seller.pk
    assert "code" not in response.data
    sale = Sale.objects.get()
    assert sale.seller_id == seller.pk
    assert sale.history.get(history_type="+").history_user_id == seller.pk
    movement = StockMovement.objects.get(source_id=sale.pk)
    assert movement.created_by_id == seller.pk
    assert movement.history.get(history_type="+").history_user_id == seller.pk

    retry = client.post(url, valid_payload, format="json")
    assert retry.status_code == 201
    assert retry.data["id"] == response.data["id"]
    assert authenticated_client(setup_seller).put("/api/account/sale-code/", {"code": "5193"}, format="json").status_code == 204
    other_seller = {**payload, "seller_id": setup_seller.pk, "code": "5193"}
    assert client.post(url, other_seller, format="json").status_code == 409
    assert Sale.objects.count() == 1
    assert StockBalance.objects.get(store=store, product=product).quantity == Decimal("2.000")


def test_checkout_limits_failed_code_attempts():
    user = create_user()
    store, product = create_store_setup(user)
    register = User.objects.create_user(email="caisse@example.com", password="securepass123", is_cash_register=True)
    client = authenticated_client(register)
    url = "/api/sales/checkout/"
    caches["checkout"].clear()
    assert authenticated_client(user).put("/api/account/sale-code/", {"code": "0427"}, format="json").status_code == 204
    payload = {
        "store": store.pk,
        "lines": [{"product": product.pk, "quantity": "1"}],
        "idempotency_key": "checkout-throttled",
        "seller_id": user.pk,
        "code": "4321",
    }
    for _ in range(5):
        assert client.post(url, payload, format="json").status_code == 400
    response = client.post(url, {**payload, "code": "0427"}, format="json")
    assert response.status_code == 429
    assert not Sale.objects.exists()
    caches["checkout"].clear()


def test_register_emails_unique_cashier_codes_and_attributes_each_sale():
    store, product = create_store_setup(create_user())
    register = User.objects.create_user("caisse@example.com", "register-password", is_cash_register=True)
    client = APIClient()
    session = start_register_session(register)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {session['access']}")
    caches["checkout"].clear()
    list_url = f"/api/sales/cashiers/?store={store.pk}"
    unlock_url = "/api/sales/cashiers/unlock/"

    assert session["refresh_expiration"] is None
    assert client.post(unlock_url, {"password": "wrong"}, format="json").status_code == 400
    unlocked = client.post(unlock_url, {"password": "register-password"}, format="json")
    assert unlocked.status_code == 200
    token = unlocked.data["management_token"]
    second_session = start_register_session(register)
    other_browser = APIClient()
    other_browser.credentials(HTTP_AUTHORIZATION=f"Bearer {second_session['access']}")

    codes = []
    for name, email in (("Amal Benali", "amal@example.test"), ("Imane Idrissi", "imane@example.test")):
        form = {"name": name, "email": email, "management_token": token}
        assert client.post(list_url, {"name": name, "email": email}, format="json").status_code == 403
        assert other_browser.post(list_url, form, format="json").status_code == 403
        response = client.post(list_url, form, format="json")
        assert response.status_code == 201
        assert response.data == {"id": response.data["id"], "name": name, "email": email, "has_sale_code": True}
        cashier = User.objects.get(pk=response.data["id"])
        assert not cashier.has_usable_password()
        delivered = mail.outbox[-1]
        assert delivered.to == [email]
        code = re.search(r"\b[0-9]{4}\b", delivered.body).group()
        codes.append(code)
        assert SellerSaleCode.objects.get(seller=cashier).code_hash == sale_code_hash(code)
        assert response.data in client.get(list_url).data

        checkout = client.post("/api/sales/checkout/", {
            "store": store.pk,
            "lines": [{"product": product.pk, "quantity": "1"}],
            "idempotency_key": f"cashier-sale-{cashier.pk}",
            "code": code,
        }, format="json")
        assert checkout.status_code == 201
        assert checkout.data["seller_label"] == name
        sale = Sale.objects.get(pk=checkout.data["id"])
        assert sale.seller_id == cashier.pk
        assert sale.history.get(history_type="+").history_user_id == cashier.pk
        assert StockMovement.objects.get(source_id=sale.pk).created_by_id == cashier.pk

    assert len(set(codes)) == 2
    first_page = client.get(f"{list_url}&page=1&page_size=1&ordering=-name&has_sale_code=true")
    assert first_page.status_code == 200
    assert first_page.data["count"] == 2
    assert first_page.data["results"][0]["name"] == "Imane Idrissi"
    second_page = client.get(f"{list_url}&page=2&page_size=1&ordering=-name&has_sale_code=true")
    assert second_page.data["results"][0]["name"] == "Amal Benali"
    filtered = client.get(f"{list_url}&page=1&search=Benali&email__istartswith=amal")
    assert [cashier["name"] for cashier in filtered.data["results"]] == ["Amal Benali"]
    pending = client.get(f"{list_url}&page=1&has_sale_code=false")
    assert [cashier["email"] for cashier in pending.data["results"]] == ["seller@example.com"]
    listing = authenticated_client(User.objects.get(email="seller@example.com"))
    response = listing.get("/api/sales/", {"store": store.pk, "seller_label__icontains": "Amal", "ordering": "seller_label"})
    assert response.status_code == 200
    assert [sale["seller_label"] for sale in response.data["results"]] == ["Amal Benali"]
    caches["checkout"].clear()


def test_cashier_creation_rolls_back_if_email_fails(monkeypatch):
    store, _ = create_store_setup(create_user())
    register = User.objects.create_user("caisse@example.com", "register-password", is_cash_register=True)
    client = APIClient()
    session = start_register_session(register)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {session['access']}")
    caches["checkout"].clear()
    token = client.post("/api/sales/cashiers/unlock/", {"password": "register-password"}, format="json").data["management_token"]

    def unavailable(*args, **kwargs):
        raise OSError("Mail unavailable")

    monkeypatch.setattr("sales.cashiers.EmailMessage.send", unavailable)
    response = client.post(f"/api/sales/cashiers/?store={store.pk}", {
        "name": "Cashier",
        "email": "cashier@example.test",
        "management_token": token,
    }, format="json")
    assert response.status_code == 503
    assert not User.objects.filter(email="cashier@example.test").exists()
    assert not SellerSaleCode.objects.exists()
    caches["checkout"].clear()


def test_register_can_send_first_code_from_an_existing_cashier_row(monkeypatch):
    cashier = create_user("cashier-row@example.test")
    outsider = create_user("other-store@example.test")
    store, product = create_store_setup(cashier)
    register = User.objects.create_user("caisse@example.com", "register-password", is_cash_register=True)
    client = APIClient()
    session = start_register_session(register)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {session['access']}")
    caches["checkout"].clear()
    unlock = client.post("/api/sales/cashiers/unlock/", {"password": "register-password"}, format="json")
    grant = {"management_token": unlock.data["management_token"]}
    url = f"/api/sales/cashiers/{cashier.pk}/send-code/?store={store.pk}"

    assert client.post(url, {}, format="json").status_code == 403
    assert client.post(url, {"management_token": "invalid"}, format="json").status_code == 403
    assert authenticated_client(cashier).post(url, grant, format="json").status_code == 403
    outsider_url = f"/api/sales/cashiers/{outsider.pk}/send-code/?store={store.pk}"
    assert client.post(outsider_url, grant, format="json").status_code == 404

    def unavailable(*args, **kwargs):
        raise OSError("Mail unavailable")

    with monkeypatch.context() as patch:
        patch.setattr("sales.cashiers.EmailMessage.send", unavailable)
        assert client.post(url, grant, format="json").status_code == 503
    assert not SellerSaleCode.objects.filter(seller=cashier).exists()

    response = client.post(url, grant, format="json")
    assert response.status_code == 200
    assert response.data["id"] == cashier.pk
    assert response.data["has_sale_code"] is True
    assert mail.outbox[-1].to == [cashier.email]
    code = re.search(r"\b[0-9]{4}\b", mail.outbox[-1].body).group()
    assert client.post(url, grant, format="json").status_code == 409
    assert len(mail.outbox) == 1

    checkout = client.post("/api/sales/checkout/", {
        "store": store.pk,
        "lines": [{"product": product.pk, "quantity": "1"}],
        "idempotency_key": "existing-cashier-row-sale",
        "code": code,
    }, format="json")
    assert checkout.status_code == 201
    assert checkout.data["seller"] == cashier.pk
    caches["checkout"].clear()


def test_admin_can_create_cashiers_and_send_existing_codes_with_own_session():
    seller = create_user()
    store, _ = create_store_setup(seller)
    admin = User.objects.create_user("admin@example.test", "admin-password", is_staff=True)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(admin)}")
    list_url = f"/api/sales/cashiers/?store={store.pk}"
    form = {"name": "Nora Idrissi", "email": "nora@example.test"}

    regular = authenticated_client(seller)
    assert regular.get(list_url).status_code == 403
    assert regular.post(list_url, form, format="json").status_code == 403

    global_stock = Store.objects.create(code="global-stock", name="Global stock", is_global_stock=True)
    global_url = f"/api/sales/cashiers/?store={global_stock.pk}"
    assert client.get(global_url).status_code == 403
    assert client.post(global_url, form, format="json").status_code == 403
    assert client.post("/api/sales/cashiers/unlock/", {}, format="json").status_code == 403

    response = client.post(list_url, form, format="json")
    assert response.status_code == 201
    cashier = User.objects.get(pk=response.data["id"], is_cashier_profile=True)
    assert not cashier.has_usable_password()
    assert mail.outbox[-1].to == [cashier.email]
    assert response.data in client.get(list_url).data

    pending = client.post(f"/api/sales/cashiers/{seller.pk}/send-code/?store={store.pk}", {}, format="json")
    assert pending.status_code == 200
    assert pending.data["has_sale_code"] is True
    assert mail.outbox[-1].to == [seller.email]


def test_wholesale_sale_requires_user_permission():
    user = create_user("wholesale-denied@example.com")
    store, product = create_store_setup(user)
    client = authenticated_client(user)

    response = client.post(
        "/api/sales/",
        {
            "store": store.pk,
            "payment_mode_code": "cash",
            "sale_type": Sale.Types.WHOLESALE,
            "lines": [{"product": product.pk, "quantity": "1"}],
            "idempotency_key": "sale-wholesale-denied",
        },
        format="json",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN


def test_wholesale_flag_without_direction_role_is_denied():
    user = create_user("wholesale-vendeur@example.com")
    user.can_wholesale_sale = True
    user.save(update_fields=["can_wholesale_sale"])
    store, product = create_store_setup(user)
    central = Store.objects.get(code="mbr-south")
    central_balance = StockBalance.objects.create(
        store=central, product=product, quantity=Decimal("5.000")
    )

    payload = {
        "store": store.pk,
        "sale_type": Sale.Types.WHOLESALE,
        "lines": [{"product": product.pk, "quantity": "1"}],
    }
    client = authenticated_client(user)
    assert client.post("/api/sales/", payload, format="json").status_code == 403
    offline = client.post(
        "/api/sales/sync-offline/", {"store": store.pk, "sales": [payload]}, format="json"
    )
    assert offline.status_code == 200
    assert len(offline.data["errors"]) == 1
    assert Sale.objects.count() == 0
    central_balance.refresh_from_db()
    assert central_balance.quantity == Decimal("5.000")


def test_wholesale_sale_uses_wholesale_price_and_prints_facture_pdf():
    user = create_user("wholesale-allowed@example.com")
    user.can_wholesale_sale = True
    user.can_print = True
    user.save(update_fields=["can_wholesale_sale", "can_print"])
    store, product = create_store_setup(user)
    direction = Role.objects.get(code=Role.Codes.DIRECTION)
    StoreMembership.objects.filter(user=user, store=store).update(role=direction)
    central = Store.objects.get(code="mbr-south")
    central_balance = StockBalance.objects.create(
        store=central, product=product, quantity=Decimal("5.000")
    )
    product.wholesale_price = Decimal("17.00")
    product.save(update_fields=["wholesale_price"])
    client = authenticated_client(user)

    response = client.post(
        "/api/sales/",
        {
            "store": store.pk,
            "payment_mode_code": "cash",
            "sale_type": Sale.Types.WHOLESALE,
            "lines": [{"product": product.pk, "quantity": "1"}],
            "idempotency_key": "sale-wholesale-allowed",
        },
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED, response.data
    sale = Sale.objects.get(id=response.data["id"])
    assert sale.sale_type == Sale.Types.WHOLESALE
    assert sale.store_id == store.pk
    assert sale.stock_store_id == central.pk
    assert sale.total == Decimal("17.00")
    central_balance.refresh_from_db()
    assert central_balance.quantity == Decimal("4.000")
    assert StockBalance.objects.get(store=store, product=product).quantity == Decimal("3.000")

    pdf_response = client.get(f"/api/sales/{sale.pk}/facture/")
    assert pdf_response.status_code == status.HTTP_200_OK
    assert pdf_response["Content-Type"] == "application/pdf"
    assert pdf_response.content.startswith(b"%PDF")

    void_response = client.post(f"/api/sales/{sale.pk}/void/", {"reason": "Test"}, format="json")
    assert void_response.status_code == status.HTTP_200_OK
    central_balance.refresh_from_db()
    assert central_balance.quantity == Decimal("5.000")


def test_confirm_promotion_sale_reduces_component_stock():
    user = create_user("promo-seller@example.com")
    store, product = create_store_setup(user)
    category = product.category
    second_product = Product.objects.create(
        reference="ART-002",
        barcode="ART-002",
        name="Article promotion",
        category=category,
        purchase_price=Decimal("8.00"),
        counter_price=Decimal("18.00"),
        default_stock_alert=Decimal("2.000"),
    )
    StockBalance.objects.create(
        store=store,
        product=second_product,
        quantity=Decimal("5.000"),
        min_stock=Decimal("1.000"),
        average_cost=Decimal("8.00"),
    )
    promotion = Promotion.objects.create(
        store=store,
        name="Pack test",
        selling_price=Decimal("40.00"),
        status=Promotion.Statuses.ACTIVE,
        created_by=user,
    )
    PromotionLine.objects.create(
        promotion=promotion,
        product=product,
        quantity=Decimal("2.000"),
    )
    PromotionLine.objects.create(
        promotion=promotion,
        product=second_product,
        quantity=Decimal("1.000"),
    )
    client = authenticated_client(user)

    response = client.post(
        "/api/sales/",
        {
            "store": store.pk,
            "payment_mode_code": "cash",
            "promotion_lines": [
                {"promotion": promotion.pk, "quantity": "1", "unit_price": "40.00"}
            ],
            "idempotency_key": "sale-promo-001",
        },
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED
    sale = Sale.objects.get(id=response.data["id"])
    assert sale.total == Decimal("40.00")
    assert SalePromotionLine.objects.filter(sale=sale, promotion=promotion).exists()
    assert StockBalance.objects.get(store=store, product=product).quantity == Decimal(
        "1.000"
    )
    assert StockBalance.objects.get(
        store=store, product=second_product
    ).quantity == Decimal("4.000")


def test_promotions_bulk_delete_removes_selected_promotions():
    user = create_user("promo-bulk@example.com")
    user.can_create_promotion = True
    user.save(update_fields=["can_create_promotion"])
    store, _product = create_store_setup(user, Role.Codes.RESPONSABLE)
    first = Promotion.objects.create(
        store=store,
        name="Bulk promo 1",
        selling_price=Decimal("10.00"),
        created_by=user,
    )
    second = Promotion.objects.create(
        store=store,
        name="Bulk promo 2",
        selling_price=Decimal("12.00"),
        created_by=user,
    )
    client = authenticated_client(user)

    response = client.delete(
        "/api/sales/promotions/bulk-delete/",
        {"ids": [first.pk, second.pk]},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.data["deleted"] == 2
    assert not Promotion.objects.filter(pk__in=[first.pk, second.pk]).exists()


def test_payment_mode_list_filters_active_modes():
    user = create_user("payment-mode-filter@example.com")
    active = PaymentMode.objects.create(
        code="active-filter-test", name="Actif filtre", is_active=True
    )
    inactive = PaymentMode.objects.create(
        code="inactive-filter-test", name="Inactif filtre", is_active=False
    )
    client = authenticated_client(user)

    response = client.get("/api/sales/payment-modes/", {"is_active": "true"})

    assert response.status_code == status.HTTP_200_OK
    ids = {item["id"] for item in response.data["results"]}
    assert active.pk in ids
    assert inactive.pk not in ids


def test_promotion_eligible_stores_marks_missing_stock_as_disabled():
    staff = create_user("promotion-admin@example.com")
    staff.is_staff = True
    staff.is_superuser = True
    staff.can_create_promotion = True
    staff.save(update_fields=["is_staff", "is_superuser", "can_create_promotion"])
    category, _ = Category.objects.get_or_create(
        code="promo-cat", defaults={"name": "Famille promotion"}
    )
    product = Product.objects.create(
        reference="PROMO-001",
        barcode="PROMO-001",
        name="Article promotion eligible",
        category=category,
        purchase_price=Decimal("10.00"),
        counter_price=Decimal("20.00"),
        default_stock_alert=Decimal("1.000"),
    )
    eligible_store = Store.objects.create(
        code="eligible-store", name="Magasin eligible", is_active=True
    )
    disabled_store = Store.objects.create(
        code="disabled-store", name="Magasin disabled", is_active=True
    )
    StockBalance.objects.create(
        store=eligible_store,
        product=product,
        quantity=Decimal("3.000"),
        average_cost=Decimal("10.00"),
    )
    StockBalance.objects.create(
        store=disabled_store,
        product=product,
        quantity=Decimal("1.000"),
        average_cost=Decimal("10.00"),
    )
    client = authenticated_client(staff)

    response = client.get(
        "/api/sales/promotions/eligible-stores/",
        {"product_ids": str(product.pk), "quantities": "2"},
    )

    assert response.status_code == status.HTTP_200_OK
    eligibility = {item["id"]: item for item in response.data}
    assert eligibility[eligible_store.pk]["is_eligible"] is True
    assert eligibility[disabled_store.pk]["is_eligible"] is False
    assert eligibility[disabled_store.pk]["missing_products"][0]["product"] == product.pk


def test_staff_can_create_promotion_for_multiple_eligible_stores():
    staff = create_user("promotion-bulk-admin@example.com")
    staff.is_staff = True
    staff.is_superuser = True
    staff.can_create_promotion = True
    staff.save(update_fields=["is_staff", "is_superuser", "can_create_promotion"])
    category, _ = Category.objects.get_or_create(
        code="promo-bulk-cat", defaults={"name": "Famille promotion bulk"}
    )
    product = Product.objects.create(
        reference="PROMO-002",
        barcode="PROMO-002",
        name="Article promotion bulk",
        category=category,
        purchase_price=Decimal("8.00"),
        counter_price=Decimal("18.00"),
        default_stock_alert=Decimal("1.000"),
    )
    first_store = Store.objects.create(
        code="promo-store-1", name="Magasin promo 1", is_active=True
    )
    second_store = Store.objects.create(
        code="promo-store-2", name="Magasin promo 2", is_active=True
    )
    for store in (first_store, second_store):
        StockBalance.objects.create(
            store=store,
            product=product,
            quantity=Decimal("4.000"),
            average_cost=Decimal("8.00"),
        )
    client = authenticated_client(staff)

    response = client.post(
        "/api/sales/promotions/",
        {
            "stores": [first_store.pk, second_store.pk],
            "name": "Pack multi magasins",
            "selling_price": "30.00",
            "status": Promotion.Statuses.ACTIVE,
            "lines": [{"product": product.pk, "quantity": "2"}],
        },
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED
    assert response.data["count"] == 2
    assert Promotion.objects.filter(name="Pack multi magasins").count() == 2
    assert set(
        Promotion.objects.filter(name="Pack multi magasins").values_list(
            "store_id", flat=True
        )
    ) == {first_store.pk, second_store.pk}


def test_low_stock_task_notifies_store_managers():
    responsible = create_user("responsable@example.com")
    store, product = create_store_setup(responsible, role_code=Role.Codes.RESPONSABLE)
    balance = StockBalance.objects.get(store=store, product=product)
    balance.quantity = Decimal("2.000")
    balance.save(update_fields=["quantity"])

    notify_low_stock_if_needed(balance.pk)

    notification = Notification.objects.get(
        user=responsible, product=product, store=store
    )
    assert notification.notification_type == Notification.Types.LOW_STOCK
    assert "Stock minimum atteint" in notification.title


def test_lecture_role_cannot_confirm_sale():
    user = create_user("lecture@example.com")
    store, product = create_store_setup(user, role_code=Role.Codes.LECTURE)
    client = authenticated_client(user)

    response = client.post(
        "/api/sales/",
        {
            "store": store.pk,
            "lines": [{"product": product.pk, "quantity": "1"}],
        },
        format="json",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN


def test_sales_list_accepts_comma_separated_status_filters():
    user = create_user("sales-filter@example.com")
    store, _product = create_store_setup(user)
    confirmed = Sale.objects.create(
        store=store, seller=user, status=Sale.Statuses.CONFIRMED
    )
    void = Sale.objects.create(store=store, seller=user, status=Sale.Statuses.VOID)
    client = authenticated_client(user)

    response = client.get(
        "/api/sales/",
        {
            "store": store.pk,
            "status": "confirmed,void",
        },
    )

    assert response.status_code == status.HTTP_200_OK
    assert {item["id"] for item in response.data["results"]} == {confirmed.pk, void.pk}


def test_sales_list_filters_by_payment_mode_id():
    user = create_user("sales-payment-mode-filter@example.com")
    store, _product = create_store_setup(user)
    cash = PaymentMode.objects.get(code="cash")
    card = PaymentMode.objects.create(code="card-test", name="Carte test")
    cash_sale = Sale.objects.create(store=store, seller=user, payment_mode=cash)
    Sale.objects.create(store=store, seller=user, payment_mode=card)
    client = authenticated_client(user)

    response = client.get(
        "/api/sales/",
        {
            "store": store.pk,
            "payment_mode": str(cash.pk),
        },
    )

    assert response.status_code == status.HTTP_200_OK
    assert [item["id"] for item in response.data["results"]] == [cash_sale.pk]
