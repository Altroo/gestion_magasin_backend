from decimal import Decimal
from io import BytesIO
import json

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook, load_workbook
from rest_framework import status
from rest_framework.test import APIClient

from catalog.models import Category, Product, ProductUnit
from notification.models import Notification, NotificationPreference
from stock.importers import STOCK_IMPORT_HEADERS
from stock.models import (
    InventorySession,
    Purchase,
    StockAddRequest,
    StockBalance,
    StockImportBatch,
    StockMovement,
    StockTransfer,
)
from store.models import Role, Store, StoreMembership

pytestmark = pytest.mark.django_db

User = get_user_model()


def authenticated_client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def create_store_setup(role_code=Role.Codes.RESPONSABLE, is_global_stock=False):
    user = User.objects.create_user(email="stock@example.com", password="securepass123")
    role, _ = Role.objects.get_or_create(
        code=role_code,
        defaults={"name": role_code.title(), "rank": 1},
    )
    if is_global_stock:
        store = Store.objects.get(code="mbr-south")
    else:
        store = Store.objects.create(
            code="stock-store-local", name="STOCK STORE LOCAL", is_active=True,
        )
    StoreMembership.objects.create(user=user, store=store, role=role)
    category = Category.objects.create(code="stock-family", name="Stock Famille")
    return user, store, category


def create_balance(store, category, reference, name, quantity, min_stock, unit=None):
    product = Product.objects.create(
        reference=reference,
        barcode=reference,
        name=name,
        category=category,
        unit=unit or ProductUnit.default(),
        purchase_price=Decimal("10.00"),
        counter_price=Decimal("25.00"),
        default_stock_alert=Decimal("2.000"),
    )
    return StockBalance.objects.create(
        store=store,
        product=product,
        quantity=Decimal(quantity),
        min_stock=Decimal(min_stock),
        average_cost=Decimal("10.00"),
    )


def stock_import_csv(lines, filename="livraison-001.csv"):
    headers = ";".join(STOCK_IMPORT_HEADERS)
    contents = "\ufeff" + "\n".join([headers, *lines]) + "\n"
    return SimpleUploadedFile(filename, contents.encode("utf-8"), content_type="text/csv")


def test_stock_import_adds_quantities_by_reference_and_barcode_and_is_retry_safe():
    user, store, category = create_store_setup(role_code=Role.Codes.DIRECTION, is_global_stock=True)
    user.can_create = True
    user.save(update_fields=["can_create"])
    balance = create_balance(store, category, "ART-STOCK", "Article importé", "5", "2")
    barcode_product = Product.objects.create(barcode="000987", name="Article par code-barres", category=category)
    client = authenticated_client(user)
    url = f"/api/stock/balances/import/?store={store.pk}"
    rows = ["ART-STOCK;2,50;", "000987;4;3,25"]

    imported = client.post(url, {"file": stock_import_csv(rows)}, format="multipart")
    assert imported.status_code == 201
    assert imported.data == {"id": imported.data["id"], "imported_count": 2, "already_imported": False}
    repeated = client.post(url, {"file": stock_import_csv(list(reversed(rows)))}, format="multipart")
    assert repeated.status_code == 200
    assert repeated.data == {**imported.data, "already_imported": True}
    balance.refresh_from_db()
    assert balance.quantity == Decimal("7.500")
    assert balance.average_cost == Decimal("10.00")
    barcode_balance = StockBalance.objects.get(store=store, product=barcode_product)
    assert barcode_balance.quantity == Decimal("4")
    assert barcode_balance.average_cost == Decimal("3.25")
    assert StockMovement.objects.filter(
        store=store, movement_type=StockMovement.Types.IMPORT, source_type="stock_import",
        source_id=imported.data["id"], created_by=user,
    ).count() == 2
    assert StockImportBatch.objects.count() == 1


def test_stock_import_workbook_rejects_invalid_rows_without_applying_other_rows():
    _, store, category = create_store_setup(is_global_stock=True)
    balance = create_balance(store, category, "ART-STOCK", "Article importé", "5", "2")
    admin = User.objects.create_user(email="admin-stock@example.test", password="securepass123", is_staff=True)
    client = authenticated_client(admin)
    url = f"/api/stock/balances/import/?store={store.pk}"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Stock"
    sheet.append(STOCK_IMPORT_HEADERS)
    sheet.append(["ART-STOCK", 3.25])
    sheet.append(["UNKNOWN", 4])

    def upload():
        with BytesIO() as buffer:
            workbook.save(buffer)
            return SimpleUploadedFile("livraison.xlsx", buffer.getvalue())

    invalid = client.post(url, {"file": upload()}, format="multipart")
    assert invalid.status_code == 400
    assert "Ligne 3" in invalid.data["details"]["file"][0]
    balance.refresh_from_db()
    assert balance.quantity == Decimal("5")
    assert not StockImportBatch.objects.exists()
    assert not StockMovement.objects.exists()

    sheet.delete_rows(3)
    valid = client.post(url, {"file": upload()}, format="multipart")
    assert valid.status_code == 201
    balance.refresh_from_db()
    assert balance.quantity == Decimal("8.250")


def test_stock_import_guide_uses_articles_layout_and_sends_both_templates():
    _, store, _ = create_store_setup(is_global_stock=True)
    admin = User.objects.create_user(email="admin-stock@example.test", password="securepass123", is_staff=True)
    client = authenticated_client(admin)
    response = client.post(f"/api/stock/balances/import-guide/?store={store.pk}", {}, format="json")
    assert response.status_code == 202
    guide = mail.outbox[-1]
    assert guide.to == [admin.email]
    assert all(section in guide.body for section in ("Formats supportés", "Structure du fichier", "Points importants"))
    assert "Guide d'importation des articles" not in guide.body
    attachments = {name: content for name, content, _ in guide.attachments}
    assert attachments["modele_stock.csv"].lstrip("\ufeff").strip() == ";".join(STOCK_IMPORT_HEADERS)
    workbook = load_workbook(BytesIO(attachments["modele_stock.xlsx"]), read_only=True)
    try:
        assert list(workbook["Stock"].values) == [STOCK_IMPORT_HEADERS]
    finally:
        workbook.close()


def test_stock_import_denies_unapproved_users_and_legacy_manual_stock_writes():
    manager, store, category = create_store_setup(is_global_stock=True)
    balance = create_balance(store, category, "ART-STOCK", "Article importé", "5", "2")
    direction, _ = Role.objects.get_or_create(
        code=Role.Codes.DIRECTION, defaults={"name": "Direction", "rank": 2}
    )
    StoreMembership.objects.filter(store=store, user=manager).update(role=direction)
    client = authenticated_client(manager)
    assert client.post(f"/api/stock/balances/import/?store={store.pk}", {"file": stock_import_csv(["ART-STOCK;1;"])}, format="multipart").status_code == 403
    assert client.post(f"/api/stock/balances/import-guide/?store={store.pk}", {}, format="json").status_code == 403

    admin = User.objects.create_user(email="admin-stock@example.test", password="securepass123", is_staff=True)
    client = authenticated_client(admin)
    assert client.post("/api/stock/balances/", {"store": store.pk, "product": balance.product_id, "quantity": "8"}, format="json").status_code == 400
    assert client.post(f"/api/stock/balances/adjust/?store={store.pk}", {"product": balance.product_id, "quantity": "3"}, format="json").status_code == 400
    assert client.patch(f"/api/stock/balances/{balance.pk}/", {"quantity": "8"}, format="json").status_code == 400
    assert client.patch(f"/api/stock/balances/{balance.pk}/threshold/", {"min_stock": "3"}, format="json").status_code == 200
    balance.refresh_from_db()
    assert balance.quantity == Decimal("5")
    assert balance.min_stock == Decimal("3")


def test_stock_list_filters_low_stock_and_numeric_quantity():
    user, store, category = create_store_setup()
    unit = ProductUnit.objects.create(code="stock-piece-test", name="Pièce stock test")
    low_balance = create_balance(
        store,
        category,
        "STK-LOW",
        "Article stock bas",
        "1.000",
        "2.000",
        unit=unit,
    )
    create_balance(store, category, "STK-OK", "Article reserve", "12.000", "4.000")
    client = authenticated_client(user)

    response = client.get(
        "/api/stock/balances/",
        {
            "store": store.pk,
            "low": "true",
            "quantity__lte": "2",
            "category_ids": str(category.pk),
            "unit_ids": str(unit.pk),
        },
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.data["count"] == 1
    assert response.data["results"][0]["id"] == low_balance.pk
    assert response.data["results"][0]["unit_name"] == unit.name


def test_stock_list_accepts_comma_separated_low_filter_values():
    user, store, category = create_store_setup()
    low_balance = create_balance(
        store, category, "STK-CSV-LOW", "Article stock bas", "1.000", "2.000"
    )
    ok_balance = create_balance(
        store, category, "STK-CSV-OK", "Article reserve", "12.000", "4.000"
    )
    client = authenticated_client(user)

    response = client.get(
        "/api/stock/balances/",
        {
            "store": store.pk,
            "low": "true,false",
        },
    )

    assert response.status_code == status.HTTP_200_OK
    assert {item["id"] for item in response.data["results"]} == {
        low_balance.pk,
        ok_balance.pk,
    }


def test_staff_stock_list_filters_store_ids_and_excludes_global_stock():
    staff = User.objects.create_superuser(
        email="stock-admin@example.com",
        password="securepass123",
    )
    category = Category.objects.create(code="stock-overview", name="Stock overview")
    global_store = Store.objects.create(
        code="mbr-stock-overview",
        name="MBR Stock overview",
        is_active=True,
        is_global_stock=True,
    )
    store = Store.objects.create(
        code="magasin-overview",
        name="Magasin overview",
        is_active=True,
        is_global_stock=False,
    )
    global_balance = create_balance(
        global_store,
        category,
        "OVR-MBR",
        "Article MBR",
        "20.000",
        "5.000",
    )
    store_balance = create_balance(
        store,
        category,
        "OVR-MAG",
        "Article magasin",
        "8.000",
        "2.000",
    )
    client = authenticated_client(staff)

    response = client.get(
        "/api/stock/balances/",
        {
            "store_ids": f"{global_store.pk},{store.pk}",
            "exclude_global_stock": "true",
            "search": "overview",
        },
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.data["count"] == 1
    assert response.data["results"][0]["id"] == store_balance.pk
    assert response.data["results"][0]["id"] != global_balance.pk


def test_stock_threshold_update_requires_management_role():
    user, store, category = create_store_setup(role_code=Role.Codes.LECTURE)
    balance = create_balance(
        store, category, "STK-READ", "Article lecture", "5.000", "2.000"
    )
    client = authenticated_client(user)

    response = client.patch(
        f"/api/stock/balances/{balance.pk}/threshold/",
        {"min_stock": "7.000"},
        format="json",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    balance.refresh_from_db()
    assert balance.min_stock == Decimal("2.000")


def test_store_cannot_update_stock_threshold_directly():
    user, store, category = create_store_setup()
    balance = create_balance(
        store, category, "STK-EDIT", "Article edit", "5.000", "2.000"
    )
    client = authenticated_client(user)

    response = client.patch(
        f"/api/stock/balances/{balance.pk}/threshold/",
        {"min_stock": "7.000"},
        format="json",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    balance.refresh_from_db()
    assert balance.min_stock == Decimal("2.000")


def test_store_cannot_bulk_delete_allocated_stock():
    user, store, category = create_store_setup()
    balance = create_balance(
        store, category, "STK-BULK", "Article bulk", "5.000", "2.000"
    )
    client = authenticated_client(user)

    response = client.delete(
        "/api/stock/balances/bulk-delete/",
        {"ids": [balance.pk]},
        format="json",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert StockBalance.objects.filter(pk=balance.pk).exists()


def test_direction_cannot_adjust_store_stock_directly():
    user, store, category = create_store_setup(
        role_code=Role.Codes.DIRECTION, is_global_stock=False
    )
    balance = create_balance(
        store, category, "STK-ADD", "Article ajout", "5.000", "2.000"
    )
    client = authenticated_client(user)

    response = client.post(
        "/api/stock/balances/adjust/",
        {
            "store": store.pk,
            "product": balance.product.pk,
            "quantity": "50.000",
            "movement_type": StockMovement.Types.ADJUSTMENT,
            "note": "Achat manuel magasin",
        },
        format="json",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    balance.refresh_from_db()
    assert balance.quantity == Decimal("5.000")
    assert StockMovement.objects.filter(
        store=store,
        product=balance.product,
        movement_type=StockMovement.Types.ADJUSTMENT,
        quantity=Decimal("50.000"),
    ).exists() is False


def test_responsable_requests_stock_addition_and_direction_approves_it(django_capture_on_commit_callbacks):
    user, store, category = create_store_setup(is_global_stock=False)
    direction = User.objects.create_user(
        email="stock-direction@example.com", password="securepass123"
    )
    direction_role, _ = Role.objects.get_or_create(
        code=Role.Codes.DIRECTION,
        defaults={"name": "Direction", "rank": 10},
    )
    central = Store.objects.get(code="mbr-south")
    StoreMembership.objects.create(user=direction, store=central, role=direction_role)
    balance = create_balance(
        store, category, "STK-REQ", "Article demande", "5.000", "2.000"
    )
    central_balance = StockBalance.objects.create(
        store=central, product=balance.product, quantity=Decimal("20.000")
    )

    client = authenticated_client(user)
    with django_capture_on_commit_callbacks(execute=True):
        create_response = client.post(
            "/api/stock/add-requests/",
            {
                "store": store.pk,
                "product": balance.product.pk,
                "quantity": "10.000",
                "unit_cost": "8.50",
                "note": "Achat local",
            },
            format="json",
        )

    assert create_response.status_code == status.HTTP_201_CREATED, create_response.data
    stock_request = StockAddRequest.objects.get(pk=create_response.data["id"])
    assert stock_request.status == StockAddRequest.Statuses.PENDING
    assert Notification.objects.filter(
        user=direction,
        notification_type=Notification.Types.STOCK_ADD_REQUEST,
        object_id=stock_request.pk,
    ).exists()
    balance.refresh_from_db()
    assert balance.quantity == Decimal("5.000")

    direction_client = authenticated_client(direction)
    approve_response = direction_client.post(
        f"/api/stock/add-requests/{stock_request.pk}/approve/",
        format="json",
    )

    assert approve_response.status_code == status.HTTP_200_OK, approve_response.data
    stock_request.refresh_from_db()
    balance.refresh_from_db()
    assert stock_request.status == StockAddRequest.Statuses.APPROVED
    assert balance.quantity == Decimal("15.000")
    assert StockMovement.objects.filter(
        store=store,
        product=balance.product,
        movement_type=StockMovement.Types.TRANSFER_IN,
        quantity=Decimal("10.000"),
        source_type="stock_add_request",
        source_id=stock_request.pk,
    ).exists()
    central_balance.refresh_from_db()
    assert central_balance.quantity == Decimal("10.000")
    assert StockMovement.objects.filter(
        store=central, source_type="stock_add_request", source_id=stock_request.pk,
        movement_type=StockMovement.Types.TRANSFER_OUT,
    ).exists()


def test_direction_bulk_approves_stock_add_requests():
    user, store, category = create_store_setup(is_global_stock=False)
    direction = User.objects.create_user(
        email="stock-direction-bulk@example.com", password="securepass123"
    )
    direction_role, _ = Role.objects.get_or_create(
        code=Role.Codes.DIRECTION,
        defaults={"name": "Direction", "rank": 10},
    )
    central = Store.objects.get(code="mbr-south")
    StoreMembership.objects.create(user=direction, store=central, role=direction_role)
    balance = create_balance(
        store, category, "STK-REQ-BULK", "Article demande bulk", "5.000", "2.000"
    )
    central_balance = StockBalance.objects.create(
        store=central, product=balance.product, quantity=Decimal("20.000")
    )
    requests = [
        StockAddRequest.objects.create(
            store=store,
            product=balance.product,
            requested_by=user,
            quantity=Decimal("4.000"),
            unit_cost=Decimal("8.50"),
        ),
        StockAddRequest.objects.create(
            store=store,
            product=balance.product,
            requested_by=user,
            quantity=Decimal("6.000"),
            unit_cost=Decimal("8.50"),
        ),
    ]

    response = authenticated_client(direction).post(
        "/api/stock/add-requests/bulk-approve/",
        {"ids": [stock_request.pk for stock_request in requests]},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.data
    assert response.data["approved"] == 2
    balance.refresh_from_db()
    assert balance.quantity == Decimal("15.000")
    central_balance.refresh_from_db()
    assert central_balance.quantity == Decimal("10.000")
    assert StockAddRequest.objects.filter(status=StockAddRequest.Statuses.APPROVED).count() == 2


def test_stock_request_remains_pending_when_mbr_south_lacks_stock():
    user, store, category = create_store_setup()
    direction = User.objects.create_user(email="stock-insufficient@example.com", password="securepass123")
    role = Role.objects.get(code=Role.Codes.DIRECTION)
    StoreMembership.objects.create(user=direction, store=Store.objects.get(code="mbr-south"), role=role)
    balance = create_balance(store, category, "STK-NO-CENTRAL", "Article sans stock central", "2.000", "1.000")
    stock_request = StockAddRequest.objects.create(
        store=store, product=balance.product, requested_by=user, quantity=Decimal("3.000")
    )

    response = authenticated_client(direction).post(
        f"/api/stock/add-requests/{stock_request.pk}/approve/", format="json"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    stock_request.refresh_from_db()
    balance.refresh_from_db()
    assert stock_request.status == StockAddRequest.Statuses.PENDING
    assert balance.quantity == Decimal("2.000")
    assert StockMovement.objects.filter(source_type="stock_add_request", source_id=stock_request.pk).count() == 0


def test_stock_add_request_respects_direction_notification_preference(django_capture_on_commit_callbacks):
    user, store, category = create_store_setup(is_global_stock=False)
    direction = User.objects.create_user(
        email="stock-direction-disabled@example.com", password="securepass123"
    )
    direction_role, _ = Role.objects.get_or_create(
        code=Role.Codes.DIRECTION,
        defaults={"name": "Direction", "rank": 10},
    )
    StoreMembership.objects.create(user=direction, store=Store.objects.get(code="mbr-south"), role=direction_role)
    preference, _ = NotificationPreference.objects.get_or_create(user=direction)
    preference.notify_stock_add_requests = False
    preference.save(update_fields=["notify_stock_add_requests", "date_updated"])
    balance = create_balance(
        store, category, "STK-REQ-DISABLED", "Article demande disabled", "5.000", "2.000"
    )

    with django_capture_on_commit_callbacks(execute=True):
        response = authenticated_client(user).post(
            "/api/stock/add-requests/",
            {
                "store": store.pk,
                "product": balance.product.pk,
                "quantity": "10.000",
                "unit_cost": "8.50",
                "note": "Achat local",
            },
            format="json",
        )

    assert response.status_code == status.HTTP_201_CREATED, response.data
    stock_request = StockAddRequest.objects.get(pk=response.data["id"])
    assert not Notification.objects.filter(
        user=direction,
        notification_type=Notification.Types.STOCK_ADD_REQUEST,
        object_id=stock_request.pk,
    ).exists()


def test_received_purchase_adds_stock_and_purchase_movement():
    user, store, category = create_store_setup(is_global_stock=True)
    product = create_balance(
        store, category, "PUR-001", "Article achat", "2.000", "1.000"
    ).product
    client = authenticated_client(user)

    response = client.post(
        "/api/stock/purchases/",
        {
            "store": store.pk,
            "supplier_name": "Fournisseur test",
            "reference": "BL-001",
            "status": "received",
            "lines": [
                {"product": product.pk, "quantity": "3.000", "unit_cost": "12.50"}
            ],
        },
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED, response.data
    purchase = Purchase.objects.get(pk=response.data["id"])
    assert purchase.status == Purchase.Statuses.RECEIVED
    balance = StockBalance.objects.get(store=store, product=product)
    assert balance.quantity == Decimal("5.000")
    assert StockMovement.objects.filter(
        store=store,
        product=product,
        movement_type=StockMovement.Types.PURCHASE,
        quantity=Decimal("3.000"),
        source_id=purchase.pk,
    ).exists()


def test_purchase_create_accepts_invoice_file_with_json_lines():
    user, store, category = create_store_setup(is_global_stock=True)
    product = create_balance(
        store, category, "PUR-FILE", "Article facture achat", "2.000", "1.000"
    ).product
    client = authenticated_client(user)
    invoice = SimpleUploadedFile(
        "bon-achat.pdf", b"%PDF-1.4 test", content_type="application/pdf"
    )

    response = client.post(
        "/api/stock/purchases/",
        {
            "store": store.pk,
            "supplier_name": "Fournisseur facture",
            "reference": "BL-FILE",
            "status": "draft",
            "lines": json.dumps(
                [{"product": product.pk, "quantity": "3.000", "unit_cost": "12.50"}]
            ),
            "invoice_file": invoice,
        },
        format="multipart",
    )

    assert response.status_code == status.HTTP_201_CREATED, response.data
    purchase = Purchase.objects.get(pk=response.data["id"])
    assert purchase.invoice_file.name.endswith(".pdf")
    assert response.data["invoice_file_url"]


def test_stores_cannot_create_local_purchases():
    user, first_store, category = create_store_setup()
    second_store = Store.objects.create(
        code="stock-purchase-second",
        name="STOCK PURCHASE SECOND",
        is_active=True,
    )
    role = Role.objects.get(code=Role.Codes.RESPONSABLE)
    StoreMembership.objects.create(user=user, store=second_store, role=role)
    first_product = create_balance(
        first_store,
        category,
        "PUR-FLT-001",
        "Article achat filtre 1",
        "2.000",
        "1.000",
    ).product
    second_product = create_balance(
        second_store,
        category,
        "PUR-FLT-002",
        "Article achat filtre 2",
        "2.000",
        "1.000",
    ).product
    client = authenticated_client(user)

    first_response = client.post(
        "/api/stock/purchases/",
        {
            "store": first_store.pk,
            "supplier_name": "Fournisseur Alpha",
            "reference": "BL-FLT-001",
            "status": "draft",
            "lines": [
                {"product": first_product.pk, "quantity": "1.000", "unit_cost": "10.00"}
            ],
        },
        format="json",
    )
    second_response = client.post(
        "/api/stock/purchases/",
        {
            "store": second_store.pk,
            "supplier_name": "Fournisseur Beta",
            "reference": "BL-FLT-002",
            "status": "draft",
            "lines": [
                {"product": second_product.pk, "quantity": "1.000", "unit_cost": "10.00"}
            ],
        },
        format="json",
    )
    assert first_response.status_code == status.HTTP_403_FORBIDDEN
    assert second_response.status_code == status.HTTP_403_FORBIDDEN
    assert Purchase.objects.count() == 0


def test_validated_transfer_moves_stock_from_mbr_to_store():
    user, source_store, category = create_store_setup(is_global_stock=True)
    target_store = Store.objects.create(
        code="stock-target", name="STOCK TARGET", is_active=True
    )
    role = Role.objects.get(code=Role.Codes.RESPONSABLE)
    StoreMembership.objects.create(user=user, store=target_store, role=role)
    source_balance = create_balance(
        source_store,
        category,
        "TR-001",
        "Article transfert",
        "20.000",
        "5.000",
    )
    client = authenticated_client(user)

    response = client.post(
        "/api/stock/transfers/",
        {
            "store": source_store.pk,
            "target_store": target_store.pk,
            "reference": "TR-DEMO",
            "status": "validated",
            "lines": [
                {
                    "product": source_balance.product.pk,
                    "quantity": "6.000",
                }
            ],
        },
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED, response.data
    transfer = StockTransfer.objects.get(pk=response.data["id"])
    assert transfer.status == StockTransfer.Statuses.VALIDATED
    source_balance.refresh_from_db()
    target_balance = StockBalance.objects.get(
        store=target_store,
        product=source_balance.product,
    )
    assert source_balance.quantity == Decimal("14.000")
    assert target_balance.quantity == Decimal("6.000")
    assert StockMovement.objects.filter(
        store=source_store,
        product=source_balance.product,
        movement_type=StockMovement.Types.TRANSFER_OUT,
        quantity=Decimal("-6.000"),
        source_id=transfer.pk,
    ).exists()


def test_validated_inventory_adjusts_stock_to_counted_quantity():
    user, store, category = create_store_setup(is_global_stock=True)
    balance = create_balance(
        store, category, "INV-001", "Article inventaire", "8.000", "1.000"
    )
    client = authenticated_client(user)

    response = client.post(
        "/api/stock/inventory/",
        {
            "store": store.pk,
            "code": "INV-2026-001",
            "title": "Inventaire juin",
            "status": "validated",
            "lines": [
                {
                    "product": balance.product.pk,
                    "expected_quantity": "8.000",
                    "counted_quantity": "6.000",
                }
            ],
        },
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED
    session = InventorySession.objects.get(pk=response.data["id"])
    assert session.status == InventorySession.Statuses.VALIDATED
    balance.refresh_from_db()
    assert balance.quantity == Decimal("6.000")
    assert StockMovement.objects.filter(
        store=store,
        product=balance.product,
        movement_type=StockMovement.Types.INVENTORY,
        quantity=Decimal("-2.000"),
        source_id=session.pk,
    ).exists()


def test_draft_inventory_can_be_edited_before_validation():
    user, store, category = create_store_setup(is_global_stock=True)
    balance = create_balance(
        store, category, "INV-EDIT", "Article inventaire edit", "8.000", "1.000"
    )
    client = authenticated_client(user)
    create_response = client.post(
        "/api/stock/inventory/",
        {
            "store": store.pk,
            "code": "INV-DRAFT",
            "title": "Inventaire draft",
            "status": "draft",
            "lines": [
                {
                    "product": balance.product.pk,
                    "expected_quantity": "8.000",
                    "counted_quantity": "8.000",
                }
            ],
        },
        format="json",
    )
    session = InventorySession.objects.get(pk=create_response.data["id"])

    response = client.put(
        f"/api/stock/inventory/{session.pk}/",
        {
            "store": store.pk,
            "code": "INV-DRAFT-UPDATED",
            "title": "Inventaire draft modifie",
            "status": "draft",
            "lines": [
                {
                    "product": balance.product.pk,
                    "expected_quantity": "8.000",
                    "counted_quantity": "7.000",
                    "note": "Comptage corrige",
                }
            ],
        },
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    session.refresh_from_db()
    line = session.lines.get()
    assert session.code == "INV-DRAFT-UPDATED"
    assert session.title == "Inventaire draft modifie"
    assert session.status == InventorySession.Statuses.DRAFT
    assert line.counted_quantity == Decimal("7.000")
    assert line.note == "Comptage corrige"


def test_validated_inventory_cannot_be_edited_or_deleted():
    user, store, category = create_store_setup(is_global_stock=True)
    balance = create_balance(
        store, category, "INV-LOCK", "Article inventaire verrouille", "8.000", "1.000"
    )
    client = authenticated_client(user)
    create_response = client.post(
        "/api/stock/inventory/",
        {
            "store": store.pk,
            "code": "INV-LOCK",
            "title": "Inventaire valide",
            "status": "validated",
            "lines": [
                {
                    "product": balance.product.pk,
                    "expected_quantity": "8.000",
                    "counted_quantity": "6.000",
                }
            ],
        },
        format="json",
    )
    session = InventorySession.objects.get(pk=create_response.data["id"])

    edit_response = client.put(
        f"/api/stock/inventory/{session.pk}/",
        {
            "store": store.pk,
            "code": "INV-LOCK-UPDATED",
            "title": "Inventaire modifie",
            "status": "draft",
            "lines": [
                {
                    "product": balance.product.pk,
                    "expected_quantity": "8.000",
                    "counted_quantity": "5.000",
                }
            ],
        },
        format="json",
    )
    delete_response = client.delete(f"/api/stock/inventory/{session.pk}/")

    assert edit_response.status_code == status.HTTP_400_BAD_REQUEST
    assert delete_response.status_code == status.HTTP_400_BAD_REQUEST
    session.refresh_from_db()
    balance.refresh_from_db()
    assert session.status == InventorySession.Statuses.VALIDATED
    assert session.code == "INV-LOCK"
    assert balance.quantity == Decimal("6.000")
