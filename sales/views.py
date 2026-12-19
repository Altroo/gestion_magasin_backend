from decimal import Decimal

from django.core.cache import caches
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Count, Sum
from django.http import Http404
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.views.decorators.debug import sensitive_variables
from rest_framework import permissions, status
from rest_framework.exceptions import Throttled, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from account.register import REGISTER_SESSION_CLAIM, SALE_BADGE_DIGITS, sale_badge_hash, sale_code_hash
from catalog.models import Product
from gestion_magasin_backend.utils import CustomPagination, split_csv_query_value
from sales.filters import CustomerFilter, PaymentModeFilter, PromotionFilter, SaleFilter
from sales.models import Customer, PaymentMode, Promotion, PromotionLine, Sale
from sales.serializers import (
    CheckoutSaleSerializer,
    CustomerSerializer,
    PaymentModeSerializer,
    PromotionCreateSerializer,
    PromotionSerializer,
    SaleCreateSerializer,
    SaleDashboardSerializer,
    SaleSerializer,
    SaleVoidSerializer,
)
from sales.services import create_sale, void_sale
from sales.pdf import build_sale_facture_pdf
from stock.models import StockBalance
from store.models import Role, Store
from store.permissions import (
    MANAGEMENT_ROLES,
    WRITE_ROLES,
    get_store_from_request,
    seller_memberships,
    user_has_store_access,
    user_has_store_role,
    user_store_ids,
)


def _paginate(request, queryset, serializer_class):
    paginator = CustomPagination()
    page = paginator.paginate_queryset(queryset, request)
    serializer = serializer_class(page, many=True, context={"request": request})
    return paginator.get_paginated_response(serializer.data)


def _customer_queryset(request):
    queryset = Customer.objects.select_related("store")
    if not request.user.is_staff:
        queryset = queryset.filter(store_id__in=user_store_ids(request.user))
    return CustomerFilter(request.query_params, queryset=queryset).qs


def _get_customer_for_user(request, pk):
    try:
        return _customer_queryset(request).get(pk=pk)
    except Customer.DoesNotExist:
        raise Http404(_("Aucun client ne correspond à la requête."))


def _ensure_store_write_access(user, store_id):
    if not user_has_store_access(user, store_id, roles=WRITE_ROLES):
        raise PermissionDenied("Rôle insuffisant pour ce magasin.")


def _ensure_store_management_access(user, store_id):
    if not user_has_store_access(user, store_id, roles=MANAGEMENT_ROLES):
        raise PermissionDenied("Rôle insuffisant pour ce magasin.")


def _ensure_promotion_create_permission(user):
    if user.is_staff or getattr(user, "can_create_promotion", False):
        return
    raise PermissionDenied("Vous n'avez pas les droits pour créer une promotion.")


def _ensure_wholesale_sale_permission(user, sale_type, store):
    if sale_type != Sale.Types.WHOLESALE:
        return
    if user.is_staff or (
        getattr(user, "can_wholesale_sale", False)
        and user_has_store_role(user, store.pk, Role.Codes.DIRECTION)
    ):
        return
    raise PermissionDenied("Vous n'avez pas les droits pour faire une vente en gros.")


class CustomerListCreateView(APIView):
    permission_classes = (permissions.IsAuthenticated,)

    @staticmethod
    def get(request, *args, **kwargs):
        return _paginate(request, _customer_queryset(request), CustomerSerializer)

    @staticmethod
    def post(request, *args, **kwargs):
        serializer = CustomerSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        _ensure_store_write_access(request.user, serializer.validated_data["store"].pk)
        customer = serializer.save()
        return Response(
            CustomerSerializer(customer).data, status=status.HTTP_201_CREATED
        )


class CustomerDetailEditDeleteView(APIView):
    permission_classes = (permissions.IsAuthenticated,)

    def get(self, request, pk, *args, **kwargs):
        return Response(
            CustomerSerializer(_get_customer_for_user(request, pk)).data,
            status=status.HTTP_200_OK,
        )

    def put(self, request, pk, *args, **kwargs):
        customer = _get_customer_for_user(request, pk)
        _ensure_store_write_access(request.user, customer.store_id)
        serializer = CustomerSerializer(customer, data=request.data)
        serializer.is_valid(raise_exception=True)
        next_store = serializer.validated_data.get("store", customer.store)
        _ensure_store_write_access(request.user, next_store.pk)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)

    def patch(self, request, pk, *args, **kwargs):
        customer = _get_customer_for_user(request, pk)
        _ensure_store_write_access(request.user, customer.store_id)
        serializer = CustomerSerializer(customer, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        next_store = serializer.validated_data.get("store", customer.store)
        _ensure_store_write_access(request.user, next_store.pk)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)

    def delete(self, request, pk, *args, **kwargs):
        customer = _get_customer_for_user(request, pk)
        _ensure_store_management_access(request.user, customer.store_id)
        customer.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class PaymentModeListCreateView(APIView):
    permission_classes = (permissions.IsAuthenticated,)

    def get_permissions(self):
        if self.request.method == "POST":
            return [permissions.IsAdminUser()]
        return super().get_permissions()

    @staticmethod
    def get(request, *args, **kwargs):
        queryset = PaymentModeFilter(
            request.query_params, queryset=PaymentMode.objects.all()
        ).qs
        return _paginate(request, queryset, PaymentModeSerializer)

    @staticmethod
    def post(request, *args, **kwargs):
        serializer = PaymentModeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payment_mode = serializer.save()
        return Response(
            PaymentModeSerializer(payment_mode).data, status=status.HTTP_201_CREATED
        )


class PaymentModeDetailEditDeleteView(APIView):
    permission_classes = (permissions.IsAuthenticated,)

    def get_permissions(self):
        if self.request.method in {"PUT", "PATCH", "DELETE"}:
            return [permissions.IsAdminUser()]
        return super().get_permissions()

    @staticmethod
    def get_object(pk):
        try:
            return PaymentMode.objects.get(pk=pk)
        except PaymentMode.DoesNotExist:
            raise Http404(_("Aucun mode de paiement ne correspond à la requête."))

    def get(self, request, pk, *args, **kwargs):
        return Response(
            PaymentModeSerializer(self.get_object(pk)).data, status=status.HTTP_200_OK
        )

    def put(self, request, pk, *args, **kwargs):
        serializer = PaymentModeSerializer(self.get_object(pk), data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)

    def patch(self, request, pk, *args, **kwargs):
        serializer = PaymentModeSerializer(
            self.get_object(pk), data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)

    def delete(self, request, pk, *args, **kwargs):
        self.get_object(pk).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


def _promotion_queryset(request):
    queryset = Promotion.objects.select_related("store", "created_by").prefetch_related(
        "lines",
        "lines__product",
    )
    if not request.user.is_staff:
        queryset = queryset.filter(store_id__in=user_store_ids(request.user))
    return PromotionFilter(request.query_params, queryset=queryset).qs


def _get_promotion_for_user(request, pk):
    try:
        return _promotion_queryset(request).get(pk=pk)
    except Promotion.DoesNotExist:
        raise Http404(_("Aucune promotion ne correspond à la requête."))


def _create_promotion_from_validated_data(*, store, user, data):
    lines_data = data.pop("lines")
    promotion = Promotion.objects.create(
        store=store,
        name=data["name"],
        selling_price=data["selling_price"],
        status=data.get("status", Promotion.Statuses.ACTIVE),
        start_date=data.get("start_date"),
        end_date=data.get("end_date"),
        note=data.get("note", ""),
        created_by=user if getattr(user, "is_authenticated", False) else None,
    )
    for line_data in lines_data:
        product = Product.objects.filter(
            pk=line_data["product"], is_active=True
        ).first()
        if not product:
            raise ValidationError({"product": ["Article introuvable."]})
        PromotionLine.objects.create(
            promotion=promotion,
            product=product,
            quantity=line_data["quantity"],
        )
    return promotion


def _required_quantities_from_lines(lines_data):
    required_quantities = {}
    for line_data in lines_data:
        product_id = int(line_data["product"])
        required_quantities[product_id] = (
            required_quantities.get(product_id, Decimal("0")) + line_data["quantity"]
        )
    return required_quantities


def _required_quantities_from_query(request):
    product_ids = split_csv_query_value(request.query_params.get("product_ids"))
    quantities = split_csv_query_value(request.query_params.get("quantities"))
    if not product_ids:
        raise ValidationError({"product_ids": _("Au moins un article est requis.")})
    if quantities and len(quantities) != len(product_ids):
        raise ValidationError(
            {"quantities": _("Chaque article doit avoir une quantité correspondante.")}
        )

    required_quantities = {}
    for index, raw_product_id in enumerate(product_ids):
        try:
            product_id = int(raw_product_id)
            quantity = Decimal(quantities[index]) if quantities else Decimal("1")
        except Exception:
            raise ValidationError(
                {"product_ids": _("Les articles et quantités sont invalides.")}
            )
        if quantity <= 0:
            raise ValidationError({"quantities": _("La quantité doit être positive.")})
        required_quantities[product_id] = (
            required_quantities.get(product_id, Decimal("0")) + quantity
        )
    return required_quantities


def _active_products_by_id(product_ids):
    products = {
        product.pk: product
        for product in Product.objects.filter(pk__in=product_ids, is_active=True)
    }
    missing_ids = [
        product_id for product_id in product_ids if product_id not in products
    ]
    if missing_ids:
        raise ValidationError(
            {"product_ids": _("Certains articles sont introuvables.")}
        )
    return products


def _promotion_target_stores_queryset():
    return (
        Store.objects.filter(is_active=True, is_global_stock=False)
        .exclude(code="mbr-south")
        .order_by("name")
    )


def _promotion_store_eligibility(stores, required_quantities):
    products = _active_products_by_id(required_quantities.keys())
    store_list = list(stores)
    balances = StockBalance.objects.filter(
        store_id__in=[store.pk for store in store_list],
        product_id__in=required_quantities.keys(),
    ).values("store_id", "product_id", "quantity")
    quantity_by_store_product = {
        (balance["store_id"], balance["product_id"]): balance["quantity"]
        for balance in balances
    }
    data = []
    for store in store_list:
        missing_products = []
        for product_id, required_quantity in required_quantities.items():
            available_quantity = quantity_by_store_product.get(
                (store.pk, product_id), Decimal("0")
            )
            if available_quantity < required_quantity:
                missing_products.append(
                    {
                        "product": product_id,
                        "product_name": products[product_id].name,
                        "required_quantity": str(required_quantity),
                        "available_quantity": str(available_quantity),
                    }
                )
        data.append(
            {
                "id": store.pk,
                "name": store.name,
                "code": store.code,
                "address": store.address,
                "phone": store.phone,
                "is_active": store.is_active,
                "is_global_stock": store.is_global_stock,
                "is_eligible": not missing_products,
                "missing_products": missing_products,
            }
        )
    return data


class PromotionEligibleStoresView(APIView):
    permission_classes = (permissions.IsAdminUser,)

    @staticmethod
    def get(request, *args, **kwargs):
        _ensure_promotion_create_permission(request.user)
        required_quantities = _required_quantities_from_query(request)
        return Response(
            _promotion_store_eligibility(
                _promotion_target_stores_queryset(),
                required_quantities,
            ),
            status=status.HTTP_200_OK,
        )


class PromotionListCreateView(APIView):
    permission_classes = (permissions.IsAuthenticated,)

    @staticmethod
    def get(request, *args, **kwargs):
        return _paginate(request, _promotion_queryset(request), PromotionSerializer)

    @staticmethod
    def post(request, *args, **kwargs):
        _ensure_promotion_create_permission(request.user)
        serializer = PromotionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        target_store_ids = data.pop("stores", [])
        if target_store_ids:
            if not request.user.is_staff:
                raise PermissionDenied(
                    "Seule la direction peut créer une promotion multi-magasins."
                )
            target_store_ids = list(
                dict.fromkeys(int(item) for item in target_store_ids)
            )
            stores = list(
                _promotion_target_stores_queryset().filter(pk__in=target_store_ids)
            )
            if len(stores) != len(target_store_ids):
                raise ValidationError(
                    {"stores": _("Certains magasins sont introuvables.")}
                )
            required_quantities = _required_quantities_from_lines(data["lines"])
            eligibility = _promotion_store_eligibility(stores, required_quantities)
            ineligible = [
                item["name"] for item in eligibility if not item["is_eligible"]
            ]
            if ineligible:
                raise ValidationError(
                    {
                        "stores": _(
                            "Certains magasins n'ont pas tous les articles requis : %(stores)s."
                        )
                        % {"stores": ", ".join(ineligible)}
                    }
                )

            promotions = []
            with transaction.atomic():
                for store in stores:
                    promotions.append(
                        _create_promotion_from_validated_data(
                            store=store,
                            user=request.user,
                            data={**data, "lines": list(data["lines"])},
                        )
                    )
            return Response(
                {
                    "count": len(promotions),
                    "created": PromotionSerializer(promotions, many=True).data,
                },
                status=status.HTTP_201_CREATED,
            )

        store = get_store_from_request(request, roles=WRITE_ROLES)
        promotion = _create_promotion_from_validated_data(
            store=store,
            user=request.user,
            data=data,
        )
        return Response(
            PromotionSerializer(promotion).data,
            status=status.HTTP_201_CREATED,
        )


class PromotionDetailEditDeleteView(APIView):
    permission_classes = (permissions.IsAuthenticated,)

    def get(self, request, pk, *args, **kwargs):
        return Response(
            PromotionSerializer(_get_promotion_for_user(request, pk)).data,
            status=status.HTTP_200_OK,
        )

    def put(self, request, pk, *args, **kwargs):
        _ensure_promotion_create_permission(request.user)
        promotion = _get_promotion_for_user(request, pk)
        _ensure_store_write_access(request.user, promotion.store_id)
        serializer = PromotionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        lines_data = data.pop("lines")
        promotion.name = data["name"]
        promotion.selling_price = data["selling_price"]
        promotion.status = data.get("status", Promotion.Statuses.ACTIVE)
        promotion.start_date = data.get("start_date")
        promotion.end_date = data.get("end_date")
        promotion.note = data.get("note", "")
        promotion.save()
        promotion.lines.all().delete()
        for line_data in lines_data:
            product = Product.objects.filter(
                pk=line_data["product"], is_active=True
            ).first()
            if not product:
                raise ValidationError({"product": ["Article introuvable."]})
            PromotionLine.objects.create(
                promotion=promotion,
                product=product,
                quantity=line_data["quantity"],
            )
        return Response(PromotionSerializer(promotion).data, status=status.HTTP_200_OK)

    def patch(self, request, pk, *args, **kwargs):
        _ensure_promotion_create_permission(request.user)
        promotion = _get_promotion_for_user(request, pk)
        _ensure_store_write_access(request.user, promotion.store_id)
        if set(request.data.keys()) == {"status"}:
            status_value = request.data.get("status")
            if status_value not in Promotion.Statuses.values:
                return Response(
                    {"status": ["Statut invalide."]}, status=status.HTTP_400_BAD_REQUEST
                )
            promotion.status = status_value
            promotion.save(update_fields=["status", "date_updated"])
            return Response(
                PromotionSerializer(promotion).data, status=status.HTTP_200_OK
            )
        serializer = PromotionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        lines_data = data.pop("lines")
        promotion.name = data["name"]
        promotion.selling_price = data["selling_price"]
        promotion.status = data.get("status", Promotion.Statuses.ACTIVE)
        promotion.start_date = data.get("start_date")
        promotion.end_date = data.get("end_date")
        promotion.note = data.get("note", "")
        promotion.save()
        promotion.lines.all().delete()
        for line_data in lines_data:
            product = Product.objects.filter(
                pk=line_data["product"], is_active=True
            ).first()
            if not product:
                raise ValidationError({"product": ["Article introuvable."]})
            PromotionLine.objects.create(
                promotion=promotion,
                product=product,
                quantity=line_data["quantity"],
            )
        return Response(PromotionSerializer(promotion).data, status=status.HTTP_200_OK)

    def delete(self, request, pk, *args, **kwargs):
        _ensure_promotion_create_permission(request.user)
        promotion = _get_promotion_for_user(request, pk)
        _ensure_store_management_access(request.user, promotion.store_id)
        promotion.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class BulkDeletePromotionsView(APIView):
    permission_classes = (permissions.IsAuthenticated,)

    @staticmethod
    def delete(request, *args, **kwargs):
        _ensure_promotion_create_permission(request.user)
        ids = request.data.get("ids")
        if not ids or not isinstance(ids, list):
            raise ValidationError({"ids": _("Une liste d'identifiants est requise.")})

        try:
            ids = [int(item) for item in ids]
        except (TypeError, ValueError):
            raise ValidationError({"ids": _("Les identifiants doivent être entiers.")})

        queryset = _promotion_queryset(request).filter(pk__in=ids)
        promotions = list(queryset)
        if len(promotions) != len(set(ids)):
            raise ValidationError({"ids": _("Certaines promotions sont introuvables.")})

        for store_id in {promotion.store_id for promotion in promotions}:
            _ensure_store_management_access(request.user, store_id)

        deleted, _deleted_breakdown = queryset.delete()
        return Response({"deleted": deleted}, status=status.HTTP_200_OK)


def _sale_queryset(request):
    queryset = Sale.objects.select_related(
        "store", "seller", "customer", "payment_mode"
    ).prefetch_related(
        "lines",
        "lines__product",
        "promotion_lines",
        "promotion_lines__promotion",
    )
    if not request.user.is_staff:
        queryset = queryset.filter(store_id__in=user_store_ids(request.user))
    return SaleFilter(request.query_params, queryset=queryset).qs


def _sale_base_queryset(request):
    queryset = Sale.objects.select_related(
        "store", "seller", "customer", "payment_mode"
    ).prefetch_related(
        "lines",
        "lines__product",
        "promotion_lines",
        "promotion_lines__promotion",
    )
    if not request.user.is_staff:
        queryset = queryset.filter(store_id__in=user_store_ids(request.user))
    return queryset


def _get_sale_for_user(request, pk):
    try:
        return _sale_base_queryset(request).get(pk=pk)
    except Sale.DoesNotExist:
        raise Http404(_("Aucune vente ne correspond à la requête."))


class SaleListCreateView(APIView):
    permission_classes = (permissions.IsAuthenticated,)

    @staticmethod
    def get(request, *args, **kwargs):
        return _paginate(request, _sale_queryset(request), SaleSerializer)

    @staticmethod
    def post(request, *args, **kwargs):
        store = get_store_from_request(request, roles=WRITE_ROLES)
        serializer = SaleCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        _ensure_wholesale_sale_permission(
            request.user,
            serializer.validated_data.get("sale_type"),
            store,
        )
        sale = create_sale(
            store=store, user=request.user, validated_data=serializer.validated_data
        )
        return Response(SaleSerializer(sale).data, status=status.HTTP_201_CREATED)


def _checkout_sellers(store):
    return seller_memberships().filter(store=store).select_related("user__sale_code")


def _checkout_store(request):
    if not request.user.is_cash_register:
        raise PermissionDenied("Connectez-vous avec le compte caisse pour enregistrer une vente.")
    return get_store_from_request(request, roles=WRITE_ROLES)


@sensitive_variables("code")
def _checkout_seller(request, store, code, seller_id):
    eligible = _checkout_sellers(store)
    if seller_id is not None:
        # Old register clients still identify a seller explicitly during rollout.
        eligible = eligible.filter(user_id=seller_id)
        membership = eligible.first()
        if membership is None:
            raise PermissionDenied("Ce vendeur n’est pas autorisé pour ce magasin.")
        if not hasattr(membership.user, "sale_code"):
            raise ValidationError({"code": ["Ce vendeur doit configurer son code de vente."]})
    attempts = caches["checkout"]
    session = request.auth.get(REGISTER_SESSION_CLAIM) if request.auth else None
    key = f"checkout-pin-attempts:{session or request.user.pk}"
    attempts.add(key, 0, timeout=900)
    try:
        count = attempts.incr(key)
    except ValueError:
        attempts.add(key, 0, timeout=900)
        count = attempts.incr(key)
    if count > 5:
        raise Throttled()
    if len(code) == SALE_BADGE_DIGITS:
        membership = eligible.filter(
            user__is_cashier_profile=True, user__sale_code__badge_hash=sale_badge_hash(code),
        ).first()
    else:
        membership = eligible.filter(user__sale_code__code_hash=sale_code_hash(code)).first()
    if membership is None:
        message = (
            "Badge de caisse invalide pour ce magasin."
            if len(code) == SALE_BADGE_DIGITS else "Code de vente incorrect pour ce magasin."
        )
        raise ValidationError({"code": [message]})
    try:
        attempts.decr(key)
    except ValueError:
        pass
    return membership.user


class CheckoutSaleView(APIView):
    permission_classes = (permissions.IsAuthenticated,)

    @staticmethod
    def get(request, *args, **kwargs):
        store = _checkout_store(request)
        memberships = _checkout_sellers(store).order_by("user__first_name", "user__last_name", "user__email")
        return Response([
            {"id": entry.user_id, "name": str(entry.user), "has_sale_code": hasattr(entry.user, "sale_code")}
            for entry in memberships
        ])

    @staticmethod
    @sensitive_variables()
    def post(request, *args, **kwargs):
        store = _checkout_store(request)
        serializer = CheckoutSaleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if data["store"] != store.pk:
            raise ValidationError({"store": ["Magasin invalide."]})
        seller = _checkout_seller(request, store, data.pop("code"), data.pop("seller_id", None))
        _ensure_wholesale_sale_permission(seller, data["sale_type"], store)
        try:
            sale = create_sale(store=store, user=seller, validated_data=data)
        except IntegrityError:
            sale = Sale.objects.filter(store=store, idempotency_key=data["idempotency_key"]).first()
            if sale is None:
                raise
        if sale.seller_id != seller.pk:
            return Response(
                {"detail": "Cette vente a déjà été enregistrée par un autre vendeur."},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(SaleSerializer(sale).data, status=status.HTTP_201_CREATED)


class SaleDetailEditDeleteView(APIView):
    permission_classes = (permissions.IsAuthenticated,)

    def get(self, request, pk, *args, **kwargs):
        return Response(
            SaleSerializer(_get_sale_for_user(request, pk)).data,
            status=status.HTTP_200_OK,
        )

    def put(self, request, pk, *args, **kwargs):
        sale = _get_sale_for_user(request, pk)
        _ensure_store_management_access(request.user, sale.store_id)
        _ensure_wholesale_sale_permission(request.user, sale.sale_type, sale.store)
        serializer = SaleSerializer(sale, data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)

    def patch(self, request, pk, *args, **kwargs):
        sale = _get_sale_for_user(request, pk)
        _ensure_store_management_access(request.user, sale.store_id)
        _ensure_wholesale_sale_permission(request.user, sale.sale_type, sale.store)
        serializer = SaleSerializer(sale, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)

    def delete(self, request, pk, *args, **kwargs):
        sale = _get_sale_for_user(request, pk)
        _ensure_store_management_access(request.user, sale.store_id)
        _ensure_wholesale_sale_permission(request.user, sale.sale_type, sale.store)
        sale.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class SaleSyncOfflineView(APIView):
    permission_classes = (permissions.IsAuthenticated,)

    @staticmethod
    def post(request, *args, **kwargs):
        store = get_store_from_request(request, roles=WRITE_ROLES)
        payload = request.data.get("sales", [])
        if not isinstance(payload, list):
            return Response(
                {"detail": "sales doit être une liste."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        results = []
        errors = []
        for index, sale_payload in enumerate(payload):
            serializer = SaleCreateSerializer(data=sale_payload)
            if not serializer.is_valid():
                errors.append({"index": index, "errors": serializer.errors})
                continue
            try:
                _ensure_wholesale_sale_permission(
                    request.user,
                    serializer.validated_data.get("sale_type"),
                    store,
                )
                sale = create_sale(
                    store=store,
                    user=request.user,
                    validated_data=serializer.validated_data,
                )
                results.append(SaleSerializer(sale).data)
            except Exception as exc:
                errors.append({"index": index, "errors": str(exc)})
        return Response(
            {"results": results, "errors": errors}, status=status.HTTP_200_OK
        )


class SaleVoidView(APIView):
    permission_classes = (permissions.IsAuthenticated,)

    @staticmethod
    def post(request, pk, *args, **kwargs):
        sale = _get_sale_for_user(request, pk)
        _ensure_store_management_access(request.user, sale.store_id)
        _ensure_wholesale_sale_permission(request.user, sale.sale_type, sale.store)
        serializer = SaleVoidSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        sale = void_sale(
            sale=sale,
            user=request.user,
            reason=serializer.validated_data.get("reason", ""),
        )
        return Response(SaleSerializer(sale).data, status=status.HTTP_200_OK)


class SaleFacturePdfView(APIView):
    permission_classes = (permissions.IsAuthenticated,)

    @staticmethod
    def get(request, pk, *args, **kwargs):
        sale = _get_sale_for_user(request, pk)
        if sale.sale_type != Sale.Types.WHOLESALE:
            raise ValidationError(
                {"sale_type": ["Seules les ventes en gros ont une facture."]}
            )
        _ensure_wholesale_sale_permission(request.user, sale.sale_type, sale.store)
        if not request.user.is_staff and not getattr(request.user, "can_print", False):
            raise PermissionDenied("Vous n'avez pas les droits pour imprimer.")
        language = request.query_params.get("language", "fr")
        if language not in ("fr", "en"):
            raise ValidationError({"language": "Langue non prise en charge."})
        return build_sale_facture_pdf(sale, language=language)


class SaleDashboardView(APIView):
    permission_classes = (permissions.IsAuthenticated,)

    @staticmethod
    def get(request, *args, **kwargs):
        store = get_store_from_request(request)
        today = timezone.localdate()
        sales_qs = Sale.objects.filter(
            store=store, status=Sale.Statuses.CONFIRMED, date_created__date=today
        )
        aggregate = sales_qs.aggregate(
            sales_count=Count("id"), total_sales=Sum("total")
        )
        low_stock_count = sum(
            1
            for balance in StockBalance.objects.filter(store=store).select_related(
                "product"
            )
            if balance.is_low_stock
        )
        data = {
            "sales_count": aggregate["sales_count"] or 0,
            "total_sales": aggregate["total_sales"] or Decimal("0"),
            "low_stock_count": low_stock_count,
            "products_count": Product.objects.filter(is_active=True).count(),
        }
        return Response(SaleDashboardSerializer(data).data, status=status.HTTP_200_OK)
