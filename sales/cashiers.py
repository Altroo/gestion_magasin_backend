import logging
import secrets

from django.contrib.auth.hashers import check_password
from django.core import signing
from django.core.cache import caches
from django.core.mail import EmailMessage
from django.db import IntegrityError, transaction
from django.db.models import Case, CharField, F, Value, When
from django.db.models.functions import Coalesce, Concat, Lower, NullIf, Trim
from django.http import Http404
from django.views.decorators.debug import sensitive_variables
from rest_framework import permissions, serializers, status
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from account.models import CustomUser, SellerSaleCode
from account.register import REGISTER_SESSION_CLAIM, sale_code_hash
from gestion_magasin_backend.utils import CustomPagination
from sales.filters import CashierFilter
from store.models import Role, StoreMembership
from store.permissions import WRITE_ROLES, cash_register_stores, get_store_from_request, seller_memberships


logger = logging.getLogger(__name__)
MANAGEMENT_TOKEN_SALT = "gestion-magasin.cashier-management"
MANAGEMENT_TOKEN_AGE = 600


class CashierEmailUnavailable(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = "Impossible d’envoyer le code par e-mail. Réessayez dans un instant."


class CashierCodeAlreadyAssigned(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "Ce caissier a déjà un code de vente."


class CashierUnlockThrottle(UserRateThrottle):
    rate = "5/min"
    scope = "cashier_management_unlock"
    cache = caches["checkout"]


class CashierUnlockSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True, max_length=4096, trim_whitespace=False)


class CashierManagementSerializer(serializers.Serializer):
    management_token = serializers.CharField(write_only=True, max_length=512, required=False)


class CashierCreateSerializer(CashierManagementSerializer):
    name = serializers.CharField(max_length=100)
    email = serializers.EmailField(max_length=254)


def _require_register(request):
    if not request.user.is_cash_register:
        raise PermissionDenied("Connectez-vous avec le compte Caisse.")


def _cashier_store(request):
    user = request.user
    if user.pointage_only or not (user.is_cash_register or user.is_staff):
        raise PermissionDenied("Connectez-vous avec le compte Caisse ou un compte administrateur.")
    store = get_store_from_request(request, roles=WRITE_ROLES)
    if not cash_register_stores().filter(pk=store.pk).exists():
        raise PermissionDenied("Ce magasin ne dispose pas de caisse.")
    return store


def _management_claims(request):
    session_id = request.auth.get(REGISTER_SESSION_CLAIM) if request.auth else None
    if not session_id:
        raise PermissionDenied("Reconnectez-vous avec le compte Caisse.")
    return {"user": request.user.pk, "session": session_id}


@sensitive_variables("token")
def _check_management_token(request, token):
    try:
        claims = signing.loads(token, salt=MANAGEMENT_TOKEN_SALT, max_age=MANAGEMENT_TOKEN_AGE)
    except signing.BadSignature:
        raise PermissionDenied("Déverrouillez à nouveau la gestion des caissiers.") from None
    if claims != _management_claims(request):
        raise PermissionDenied("Déverrouillez à nouveau la gestion des caissiers.")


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


class CashierUnlockView(APIView):
    permission_classes = (permissions.IsAuthenticated,)
    throttle_classes = (CashierUnlockThrottle,)

    @staticmethod
    @sensitive_variables()
    def post(request):
        _require_register(request)
        claims = _management_claims(request)
        serializer = CashierUnlockSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if not check_password(serializer.validated_data["password"], request.user.password):
            raise ValidationError({"password": ["Mot de passe du compte Caisse incorrect."]})
        token = signing.dumps(claims, salt=MANAGEMENT_TOKEN_SALT)
        return Response({"management_token": token}, headers={"Cache-Control": "no-store"})


class CashierListCreateView(APIView):
    permission_classes = (permissions.IsAuthenticated,)

    @staticmethod
    def get(request):
        store = _cashier_store(request)
        memberships = seller_memberships().filter(store=store).select_related("user__sale_code").alias(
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
            return Response([_cashier_data(member.user) for member in memberships])
        paginator = CustomPagination()
        page = paginator.paginate_queryset(memberships, request)
        return paginator.get_paginated_response([_cashier_data(member.user) for member in page])

    @staticmethod
    @sensitive_variables()
    @transaction.atomic
    def post(request):
        store = _cashier_store(request)
        serializer = CashierCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if request.user.is_cash_register:
            _check_management_token(request, data.get("management_token", ""))

        email = data["email"].lower()
        user = CustomUser.objects.select_for_update().filter(email__iexact=email).first()
        if user is None:
            try:
                with transaction.atomic():
                    user = CustomUser.objects.create_user(email, None, is_cashier_profile=True, cashier_name=data["name"])
            except IntegrityError:
                raise ValidationError({"email": ["Un compte existe déjà pour cette adresse e-mail."]}) from None
            role = Role.objects.get(code=Role.Codes.VENDEUR)
            StoreMembership.objects.create(user=user, store=store, role=role)
        elif not seller_memberships().filter(store=store, user=user).exists():
            raise ValidationError({"email": ["Cette adresse e-mail est déjà utilisée par un autre compte."]})
        elif hasattr(user, "sale_code"):
            raise ValidationError({"email": ["Ce caissier a déjà un code de vente."]})

        code = _assign_code(user)
        _email_code(user, code)
        return Response(_cashier_data(user), status=status.HTTP_201_CREATED)


class CashierSendCodeView(APIView):
    permission_classes = (permissions.IsAuthenticated,)

    @staticmethod
    @sensitive_variables()
    @transaction.atomic
    def post(request, pk):
        store = _cashier_store(request)
        serializer = CashierManagementSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if request.user.is_cash_register:
            _check_management_token(request, serializer.validated_data.get("management_token", ""))

        members = seller_memberships().filter(store=store).values("user_id")
        user = CustomUser.objects.select_for_update().filter(pk=pk, pk__in=members).first()
        if user is None:
            raise Http404("Ce caissier n’est plus disponible pour ce magasin.")
        if SellerSaleCode.objects.filter(seller=user).exists():
            raise CashierCodeAlreadyAssigned()

        code = _assign_code(user)
        _email_code(user, code)
        return Response(_cashier_data(user))
