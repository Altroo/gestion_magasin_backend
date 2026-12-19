import logging
import secrets

from django.core.mail import EmailMessage
from django.db import IntegrityError, transaction
from django.db.models import Case, CharField, F, Value, When
from django.db.models.functions import Coalesce, Concat, Lower, NullIf, Trim
from django.http import FileResponse, Http404
from django.utils.translation import gettext_lazy as _
from django.views.decorators.debug import sensitive_variables
from rest_framework import permissions, serializers, status
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from account.models import CustomUser, SellerSaleCode
from account.register import SALE_BADGE_DIGITS, sale_badge_hash, sale_code_hash
from gestion_magasin_backend.utils import CustomPagination
from sales.badges import build_cashier_badge
from sales.filters import CashierFilter
from store.models import Role, StoreMembership
from store.permissions import cashier_management_stores, seller_memberships


logger = logging.getLogger(__name__)


class CashierEmailUnavailable(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = "Impossible d’envoyer le code par e-mail. Réessayez dans un instant."


class CashierCodeAlreadyAssigned(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "Ce caissier a déjà un code de vente."


class CashierCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    email = serializers.EmailField(max_length=254)


def _cashier_store(request):
    stores = cashier_management_stores(request.user)
    store_id = (
        request.query_params.get("store") or request.query_params.get("store_id")
        or request.data.get("store") or request.data.get("store_id")
    )
    if store_id is not None:
        try:
            stores = stores.filter(pk=int(store_id))
        except (TypeError, ValueError):
            raise ValidationError({"store": [_("Magasin invalide.")]}) from None
    store = stores.first()
    if store is None:
        raise PermissionDenied(_("Vous ne gérez pas les caissiers de ce magasin."))
    return store


@sensitive_variables("code")
def _assign_code(user):
    # Sample without replacement, including codes whose first digit is zero.
    used = set(SellerSaleCode.objects.values_list("code_hash", flat=True))
    for number in secrets.SystemRandom().sample(range(10_000), 10_000):
        code = f"{number:04d}"
        digest = sale_code_hash(code)
        if digest in used:
            continue
        try:
            with transaction.atomic():
                SellerSaleCode.objects.create(seller=user, code_hash=digest)
        except IntegrityError:
            if SellerSaleCode.objects.filter(seller=user).exists():
                raise ValidationError({"email": ["Ce caissier a déjà un code de vente."]}) from None
            continue
        return code
    raise ValidationError({"email": ["Aucun code de vente à 4 chiffres n’est disponible."]})


@sensitive_variables()
def _email_code(user, code):
    message = EmailMessage(
        "Votre code de vente Caisse",
        f"Bonjour {user},\n\nVotre code personnel de vente est {code}.\n\n"
        "Saisissez ce code à la caisse pour valider vos ventes. Gardez-le pour vous.\n\n"
        "Gestion Magasin",
        to=[user.email],
    )
    try:
        sent = message.send()
    except (OSError, ValueError) as exc:
        logger.warning("Could not deliver the code for cashier %s (%s)", user.pk, type(exc).__name__)
        raise CashierEmailUnavailable() from None
    if sent != 1:
        raise CashierEmailUnavailable()


def _cashier_data(user):
    return {"id": user.pk, "name": str(user), "email": user.email, "has_sale_code": hasattr(user, "sale_code")}


def _cashier_list_data(user):
    sale_code = getattr(user, "sale_code", None)
    return {
        **_cashier_data(user),
        "can_remove": user.is_cashier_profile,
        "can_print_badge": user.is_cashier_profile and sale_code is not None,
        "has_badge": bool(user.is_cashier_profile and sale_code and sale_code.badge_hash),
    }


def _lock_cashier(store, pk):
    user = CustomUser.objects.select_for_update().filter(pk=pk).first()
    membership = seller_memberships(include_mbr_south=True).filter(store=store, user=user).first()
    if membership is None:
        raise Http404(_("Ce caissier n’est plus disponible pour ce magasin."))
    return user, membership


class CashierListCreateView(APIView):
    permission_classes = (permissions.IsAdminUser,)

    @staticmethod
    def get(request):
        store = _cashier_store(request)
        memberships = seller_memberships(include_mbr_south=True).filter(store=store).select_related("user__sale_code").alias(
            cashier_list_name=Case(
                When(user__is_cashier_profile=True, then=F("user__cashier_name")),
                default=Coalesce(
                    NullIf(Trim(Concat("user__first_name", Value(" "), "user__last_name")), Value("")),
                    F("user__email"),
                ),
                output_field=CharField(),
            ),
            cashier_has_code=Case(
                When(user__sale_code__isnull=False, then=Value(True)), default=Value(False),
            ),
        ).order_by(Lower("cashier_list_name"), "pk")
        memberships = CashierFilter(request.query_params, queryset=memberships).qs
        if "page" not in request.query_params:
            return Response([_cashier_list_data(member.user) for member in memberships])
        paginator = CustomPagination()
        page = paginator.paginate_queryset(memberships, request)
        return paginator.get_paginated_response([_cashier_list_data(member.user) for member in page])

    @staticmethod
    @sensitive_variables()
    @transaction.atomic
    def post(request):
        store = _cashier_store(request)
        serializer = CashierCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        email = data["email"].lower()
        user = CustomUser.objects.select_for_update().filter(email__iexact=email).first()
        if user is None:
            try:
                with transaction.atomic():
                    user = CustomUser.objects.create_user(email, None, is_cashier_profile=True, cashier_name=data["name"])
            except IntegrityError:
                user = CustomUser.objects.select_for_update().filter(email__iexact=email).first()
                if user is None:
                    raise
        membership = StoreMembership.objects.filter(user=user, store=store).select_related("role").first()
        has_code = hasattr(user, "sale_code")
        if not user.is_active or user.is_cash_register or user.pointage_only or user.is_staff:
            raise ValidationError({"email": [_("Ce compte ne peut pas être ajouté aux caissiers.")]})
        if not user.is_cashier_profile and not seller_memberships(include_mbr_south=True).filter(user=user).exists():
            raise ValidationError({"email": [_("Ce compte existe déjà. Attribuez-lui un rôle de vendeur dans les permissions magasin.")]})
        if membership is not None and membership.role.code != Role.Codes.VENDEUR:
            raise ValidationError({"email": [_("Ce compte a déjà un autre rôle dans ce magasin.")]})
        if membership is not None and membership.is_active and has_code:
            raise ValidationError({"email": [_("Ce caissier est déjà affecté à ce magasin.")]})

        if membership is None:
            role = Role.objects.get(code=Role.Codes.VENDEUR)
            StoreMembership.objects.create(user=user, store=store, role=role)
        elif not membership.is_active:
            membership.is_active = True
            membership.save(update_fields=["is_active", "date_updated"])
        if has_code:
            return Response(_cashier_data(user), status=status.HTTP_200_OK)

        code = _assign_code(user)
        _email_code(user, code)
        return Response(_cashier_data(user), status=status.HTTP_201_CREATED)


class CashierSendCodeView(APIView):
    permission_classes = (permissions.IsAdminUser,)

    @staticmethod
    @sensitive_variables()
    @transaction.atomic
    def post(request, pk):
        store = _cashier_store(request)
        user, _membership = _lock_cashier(store, pk)
        if SellerSaleCode.objects.filter(seller=user).exists():
            raise CashierCodeAlreadyAssigned()

        code = _assign_code(user)
        _email_code(user, code)
        return Response(_cashier_data(user))


class CashierDetailView(APIView):
    permission_classes = (permissions.IsAdminUser,)

    @staticmethod
    @transaction.atomic
    def delete(request, pk):
        store = _cashier_store(request)
        user, membership = _lock_cashier(store, pk)
        if not user.is_cashier_profile:
            raise PermissionDenied(_("Ce compte se gère dans les permissions magasin."))

        membership.is_active = False
        membership.save(update_fields=["is_active", "date_updated"])
        if not seller_memberships(include_mbr_south=True).filter(user=user).exists():
            SellerSaleCode.objects.filter(seller=user).update(badge_hash=None)
        return Response(status=status.HTTP_204_NO_CONTENT)


class CashierBadgeView(APIView):
    permission_classes = (permissions.IsAdminUser,)

    @staticmethod
    @sensitive_variables()
    @transaction.atomic
    def post(request, pk):
        store = _cashier_store(request)
        user, _membership = _lock_cashier(store, pk)
        if not user.is_cashier_profile:
            raise PermissionDenied(_("Les badges sont réservés aux profils caissiers."))
        sale_code = SellerSaleCode.objects.select_for_update().filter(seller=user).first()
        if sale_code is None:
            raise ValidationError({"code": [_("Envoyez d’abord le code de vente à ce caissier.")]})

        pdf = issue_cashier_badge(sale_code)
        response = FileResponse(pdf, filename=f"badge-caissier-{pk}.pdf", content_type="application/pdf")
        response["Cache-Control"] = "private, no-store"
        return response


@sensitive_variables("badge")
def issue_cashier_badge(sale_code):
    badge = f"{secrets.randbelow(10 ** SALE_BADGE_DIGITS):0{SALE_BADGE_DIGITS}d}"
    pdf = build_cashier_badge(badge)
    sale_code.badge_hash = sale_badge_hash(badge)
    sale_code.save(update_fields=["badge_hash"])
    return pdf
