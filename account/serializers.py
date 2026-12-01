from base64 import b64decode
from io import BytesIO
from os import remove
from pathlib import Path

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.utils.translation import gettext as _
from rest_framework import serializers

from gestion_magasin_backend.utils import ImageProcessor
from store.models import Role, Store, StoreMembership
from .models import CustomUser


def _serialize_store_memberships(instance):
    return [
        {
            "membership_id": membership.id,
            "store_id": membership.store_id,
            "store_name": membership.store.name,
            "role": membership.role.code,
            "role_name": membership.role.name,
            "is_active": membership.is_active,
        }
        for membership in instance.store_memberships.select_related("store", "role").all()
    ]


def _sync_store_memberships(user, stores_data):
    if stores_data is None:
        return

    submitted_store_ids = []
    for item in stores_data:
        store_id = item.get("store_id") or item.get("store")
        role_code = item.get("role") or item.get("role_code")
        try:
            store_id = int(store_id)
        except (TypeError, ValueError):
            raise serializers.ValidationError(
                {"stores": _("Magasin invalide pour l'utilisateur.")}
            )
        if store_id in submitted_store_ids:
            raise serializers.ValidationError(
                {"stores": _("Un magasin ne peut être affecté qu'une seule fois.")}
            )

        try:
            store = Store.objects.get(pk=store_id, is_active=True)
        except Store.DoesNotExist:
            raise serializers.ValidationError(
                {"stores": _("Magasin invalide pour l'utilisateur.")}
            )

        try:
            role = Role.objects.get(code=role_code)
        except Role.DoesNotExist:
            raise serializers.ValidationError(
                {"stores": _("Rôle magasin invalide pour l'utilisateur.")}
            )

        StoreMembership.objects.update_or_create(
            user=user,
            store=store,
            defaults={"role": role, "is_active": True},
        )
        submitted_store_ids.append(store_id)

    user.store_memberships.exclude(store_id__in=submitted_store_ids).delete()


def _normalize_pointage_only_permissions(validated_data):
    if not validated_data.get("pointage_only"):
        if not validated_data.get("is_staff"):
            validated_data["can_create_promotion"] = False
        return

    validated_data.update(
        {
            "is_staff": False,
            "can_view": True,
            "can_print": False,
            "can_create": True,
            "can_edit": True,
            "can_delete": True,
            "can_create_promotion": False,
            "can_wholesale_sale": False,
        }
    )


class CreateAccountSerializer(serializers.ModelSerializer):
    avatar = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    avatar_cropped = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    gender = serializers.CharField(required=False, allow_blank=True)
    stores = serializers.ListField(
        child=serializers.DictField(), required=False, write_only=True
    )

    @staticmethod
    def validate_gender(value):
        if not value:
            return ""
        if value == "Homme":
            return "H"
        elif value == "Femme":
            return "F"
        else:
            raise serializers.ValidationError(
                _("Valeur du sexe invalide : %(value)s. Doit être 'Homme' ou 'Femme'.")
                % {"value": value}
            )

    @staticmethod
    def _process_image_field(field_name, validated_data):
        field_value = validated_data.get(field_name)
        if not field_value:
            return None
        if hasattr(field_value, "read"):
            try:
                field_value.seek(0)
                data = field_value.read()
                result = ImageProcessor.convert_to_webp(data)
                if result is None:
                    raise serializers.ValidationError(
                        _("Format d'image non reconnu pour %(field)s")
                        % {"field": field_name}
                    )
                return result
            except Exception as e:
                raise serializers.ValidationError(
                    f"Invalid file upload for {field_name}: {str(e)}"
                )
        if isinstance(field_value, str) and field_value.startswith("data:image"):
            try:
                if ";base64," not in field_value:
                    raise serializers.ValidationError(
                        f"Format d'image base64 invalide pour {field_name}"
                    )
                parts = field_value.split(";base64,", 1)
                if len(parts) != 2:
                    raise serializers.ValidationError(
                        f"Données base64 mal formées pour {field_name}"
                    )
                format_, imgstr = parts
                if not format_.startswith("data:image/"):
                    raise serializers.ValidationError(
                        f"Type MIME d'image invalide pour {field_name}"
                    )
                max_base64_length = getattr(
                    settings, "MAX_BASE64_IMAGE_SIZE", 15 * 1024 * 1024
                )
                if len(imgstr) > max_base64_length:
                    raise serializers.ValidationError(
                        f"Image trop grande pour {field_name}: {len(imgstr)} octets "
                        f"(max {max_base64_length}). "
                        f"Veuillez télécharger une image plus petite."
                    )
                try:
                    data = b64decode(imgstr)
                except Exception as decode_error:
                    raise serializers.ValidationError(
                        f"Encodage base64 invalide pour {field_name}: {str(decode_error)}"
                    )
                result = ImageProcessor.convert_to_webp(data)
                if result is None:
                    raise serializers.ValidationError(
                        f"Format d'image non reconnu pour {field_name}"
                    )
                return result
            except serializers.ValidationError:
                raise
            except Exception as e:
                raise serializers.ValidationError(
                    f"Données d'image base64 invalides pour {field_name}: {str(e)}"
                )
        raise serializers.ValidationError(f"Format d'image invalide pour {field_name}")

    def create(self, validated_data):
        password = validated_data.pop("password", None)
        stores_data = validated_data.pop("stores", None)
        _normalize_pointage_only_permissions(validated_data)
        avatar = self._process_image_field("avatar", validated_data)
        avatar_cropped = self._process_image_field("avatar_cropped", validated_data)
        validated_data.pop("avatar", None)
        validated_data.pop("avatar_cropped", None)

        instance = CustomUser(**validated_data)
        if password:
            instance.set_password(password)
        if avatar:
            instance.avatar.save(avatar.name, avatar, save=False)
        if avatar_cropped:
            instance.avatar_cropped.save(
                avatar_cropped.name, avatar_cropped, save=False
            )
        instance.save()
        _sync_store_memberships(instance, stores_data)
        return instance

    class Meta:
        model = CustomUser
        fields = [
            "email",
            "password",
            "first_name",
            "last_name",
            "gender",
            "avatar",
            "avatar_cropped",
            "is_staff",
            "is_active",
            "default_password_set",
            "can_view",
            "can_print",
            "can_create",
            "can_edit",
            "can_delete",
            "can_create_promotion",
            "can_wholesale_sale",
            "pointage_only",
            "stores",
        ]
        extra_kwargs = {
            "password": {"write_only": True},
            "default_password_set": {"default": False},
        }

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        request = self.context.get("request")
        for field in ["avatar", "avatar_cropped"]:
            if getattr(instance, field):
                if request:
                    representation[field] = request.build_absolute_uri(
                        getattr(instance, field).url
                    )
                else:
                    representation[field] = getattr(instance, field).url
            else:
                representation[field] = None
        return representation


class ChangePasswordSerializer(serializers.Serializer):
    def update(self, instance, validated_data):
        pass

    def create(self, validated_data):
        pass

    old_password = serializers.CharField(required=True)
    new_password = serializers.CharField(required=True)
    new_password2 = serializers.CharField(required=True)

    @staticmethod
    def validate_new_password(value):
        validate_password(value)
        return value


class PasswordResetSerializer(serializers.Serializer):
    def update(self, instance, validated_data):
        pass

    def create(self, validated_data):
        pass

    new_password = serializers.CharField(required=True)
    new_password2 = serializers.CharField(required=True)

    def validate(self, attrs):
        if attrs.get("new_password") != attrs.get("new_password2"):
            raise serializers.ValidationError(
                {"new_password2": "Les mots de passe ne correspondent pas."}
            )
        return attrs


class UserEmailSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(max_length=255)

    class Meta:
        model = CustomUser
        fields = ["email"]
        extra_kwargs = {"email": {"write_only": True}}


class ProfileGETSerializer(serializers.ModelSerializer):
    avatar = serializers.CharField(source="get_absolute_avatar_img")
    avatar_cropped = serializers.CharField(source="get_absolute_avatar_cropped_img")
    gender = serializers.SerializerMethodField()
    date_joined = serializers.DateTimeField(format="%d/%m/%Y")
    can_set_sale_code = serializers.SerializerMethodField()
    has_sale_code = serializers.SerializerMethodField()

    @staticmethod
    def get_can_set_sale_code(instance):
        from store.permissions import seller_memberships

        return seller_memberships().filter(user=instance).exists()

    @staticmethod
    def get_has_sale_code(instance):
        return hasattr(instance, "sale_code")

    @staticmethod
    def get_gender(instance):
        if instance.gender != "":
            return instance.get_gender_display()
        return None

    class Meta:
        model = CustomUser
        fields = [
            "id",
            "email",
            "first_name",
            "last_name",
            "gender",
            "avatar",
            "avatar_cropped",
            "is_staff",
            "default_password_set",
            "date_joined",
            "last_login",
            "can_view",
            "can_print",
            "can_create",
            "can_edit",
            "can_delete",
            "can_create_promotion",
            "can_wholesale_sale",
            "pointage_only",
            "can_set_sale_code",
            "has_sale_code",
        ]


class SaleCodeSerializer(serializers.Serializer):
    code = serializers.RegexField(
        r"\A[0-9]{4}\Z", trim_whitespace=False, write_only=True,
        error_messages={"invalid": "Saisissez un code de vente à 4 chiffres."},
    )


class ProfilePutSerializer(serializers.ModelSerializer):
    avatar = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    avatar_cropped = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    gender = serializers.CharField(required=False, allow_blank=True)

    class Meta:
        model = CustomUser
        fields = ["first_name", "last_name", "gender", "avatar", "avatar_cropped"]

    @staticmethod
    def validate_gender(value):
        if not value:
            return ""
        if value == "Homme":
            return "H"
        elif value == "Femme":
            return "F"
        else:
            raise serializers.ValidationError(
                f"Valeur du sexe invalide : {value}. Doit être 'Homme' ou 'Femme'."
            )

    @staticmethod
    def _process_image_field(field_name, validated_data):
        field_value = validated_data.get(field_name)
        if not field_value:
            return None, None, False
        if isinstance(field_value, str) and field_value.startswith("http"):
            return None, None, True
        if hasattr(field_value, "read"):
            try:
                field_value.seek(0)
                data = field_value.read()
                field_value.seek(0)
                webp_file = ImageProcessor.convert_to_webp(data)
                if webp_file is None:
                    raise serializers.ValidationError(
                        f"Format d'image non reconnu pour {field_name}"
                    )
                return webp_file, BytesIO(data), False
            except Exception as e:
                raise serializers.ValidationError(
                    f"Invalid file upload for {field_name}: {str(e)}"
                )
        if isinstance(field_value, str) and field_value.startswith("data:image"):
            try:
                if ";base64," not in field_value:
                    raise serializers.ValidationError(
                        f"Format d'image base64 invalide pour {field_name}"
                    )
                parts = field_value.split(";base64,", 1)
                if len(parts) != 2:
                    raise serializers.ValidationError(
                        f"Données base64 mal formées pour {field_name}"
                    )
                format_, imgstr = parts
                if not format_.startswith("data:image/"):
                    raise serializers.ValidationError(
                        f"Type MIME d'image invalide pour {field_name}"
                    )
                max_base64_length = getattr(
                    settings, "MAX_BASE64_IMAGE_SIZE", 15 * 1024 * 1024
                )
                if len(imgstr) > max_base64_length:
                    raise serializers.ValidationError(
                        f"Image trop grande pour {field_name}: {len(imgstr)} octets "
                        f"(max {max_base64_length}). "
                        f"Veuillez télécharger une image plus petite."
                    )
                try:
                    data = b64decode(imgstr)
                except Exception as decode_error:
                    raise serializers.ValidationError(
                        f"Encodage base64 invalide pour {field_name}: {str(decode_error)}"
                    )
                webp_file = ImageProcessor.convert_to_webp(data)
                if webp_file is None:
                    raise serializers.ValidationError(
                        f"Format d'image non reconnu pour {field_name}"
                    )
                return webp_file, BytesIO(data), False
            except serializers.ValidationError:
                raise
            except Exception as e:
                raise serializers.ValidationError(
                    f"Données d'image base64 invalides pour {field_name}: {str(e)}"
                )
        raise serializers.ValidationError(f"Format d'image invalide pour {field_name}")

    def update(self, instance, validated_data):
        avatar_file = None
        avatar_cropped_file = None
        avatar_bytes = None
        old_avatar = instance.avatar
        old_avatar_cropped = instance.avatar_cropped

        if "avatar" in validated_data:
            avatar_file, avatar_bytes, is_url = self._process_image_field(
                "avatar", validated_data
            )
            if validated_data["avatar"] is None or validated_data["avatar"] == "":
                instance.avatar = None
                instance.avatar_cropped = None
            elif avatar_file:
                instance.avatar = avatar_file
                instance.avatar_cropped = None

        if "avatar_cropped" in validated_data:
            avatar_cropped_file, _, is_url = self._process_image_field(
                "avatar_cropped", validated_data
            )
            if (
                validated_data["avatar_cropped"] is None
                or validated_data["avatar_cropped"] == ""
            ):
                instance.avatar_cropped = None
            elif avatar_cropped_file:
                instance.avatar_cropped = avatar_cropped_file

        validated_data.pop("avatar", None)
        validated_data.pop("avatar_cropped", None)

        for attr, value in validated_data.items():
            setattr(instance, attr, value)

        instance._avatar_bytes_for_celery = avatar_bytes if avatar_file else None
        instance.save()

        if "avatar" in validated_data:
            if avatar_file and old_avatar:
                self._delete_file(old_avatar)
            if avatar_file and old_avatar_cropped:
                self._delete_file(old_avatar_cropped)
            if (
                validated_data.get("avatar") is None
                or validated_data.get("avatar") == ""
            ) and old_avatar:
                self._delete_file(old_avatar)
                if old_avatar_cropped:
                    self._delete_file(old_avatar_cropped)

        if "avatar_cropped" in validated_data:
            if avatar_cropped_file and old_avatar_cropped:
                self._delete_file(old_avatar_cropped)
            if (
                validated_data.get("avatar_cropped") is None
                or validated_data.get("avatar_cropped") == ""
            ) and old_avatar_cropped:
                self._delete_file(old_avatar_cropped)

        return instance

    @staticmethod
    def _delete_file(field):
        try:
            if field.path and Path(field.path).exists():
                remove(field.path)
        except (ValueError, FileNotFoundError, OSError):
            pass
        field.delete(save=False)

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        request = self.context.get("request")
        for field in ["avatar", "avatar_cropped"]:
            if getattr(instance, field):
                if request:
                    representation[field] = request.build_absolute_uri(
                        getattr(instance, field).url
                    )
                else:
                    representation[field] = getattr(instance, field).url
            else:
                representation[field] = None
        return representation


class UsersListSerializer(serializers.ModelSerializer):
    avatar = serializers.CharField(source="get_absolute_avatar_img")
    avatar_cropped = serializers.CharField(source="get_absolute_avatar_cropped_img")
    gender = serializers.SerializerMethodField()
    stores = serializers.SerializerMethodField()

    @staticmethod
    def get_gender(instance):
        if instance.gender != "":
            return instance.get_gender_display()
        return None

    @staticmethod
    def get_stores(instance):
        return _serialize_store_memberships(instance)

    class Meta:
        model = CustomUser
        fields = [
            "id",
            "first_name",
            "last_name",
            "avatar",
            "avatar_cropped",
            "email",
            "gender",
            "is_active",
            "is_staff",
            "date_joined",
            "date_updated",
            "last_login",
            "can_view",
            "can_print",
            "can_create",
            "can_edit",
            "can_delete",
            "can_create_promotion",
            "can_wholesale_sale",
            "pointage_only",
            "stores",
        ]
        read_only_fields = ("date_joined", "date_updated", "last_login")


class UserDetailSerializer(serializers.ModelSerializer):
    avatar = serializers.CharField(source="get_absolute_avatar_img")
    avatar_cropped = serializers.CharField(source="get_absolute_avatar_cropped_img")
    gender = serializers.SerializerMethodField()
    stores = serializers.SerializerMethodField()

    @staticmethod
    def get_gender(instance):
        if instance.gender != "":
            return instance.get_gender_display()
        return None

    @staticmethod
    def get_stores(instance):
        return _serialize_store_memberships(instance)

    class Meta:
        model = CustomUser
        fields = [
            "id",
            "first_name",
            "last_name",
            "avatar",
            "avatar_cropped",
            "email",
            "gender",
            "is_active",
            "is_staff",
            "date_joined",
            "date_updated",
            "last_login",
            "can_view",
            "can_print",
            "can_create",
            "can_edit",
            "can_delete",
            "can_create_promotion",
            "can_wholesale_sale",
            "pointage_only",
            "stores",
        ]
        read_only_fields = ("id", "date_joined", "date_updated", "last_login")


class UserPatchSerializer(ProfilePutSerializer):
    stores = serializers.ListField(
        child=serializers.DictField(), required=False, write_only=True
    )

    class Meta(ProfilePutSerializer.Meta):
        model = CustomUser
        fields = ProfilePutSerializer.Meta.fields + [
            "id",
            "email",
            "is_active",
            "is_staff",
            "date_joined",
            "last_login",
            "can_view",
            "can_print",
            "can_create",
            "can_edit",
            "can_delete",
            "can_create_promotion",
            "can_wholesale_sale",
            "pointage_only",
            "stores",
        ]
        read_only_fields = ("id", "email", "date_joined", "last_login")

    def update(self, instance, validated_data):
        stores_data = validated_data.pop("stores", None)
        current_values = {
            "pointage_only": instance.pointage_only,
            "is_staff": instance.is_staff,
            "can_view": instance.can_view,
            "can_print": instance.can_print,
            "can_create": instance.can_create,
            "can_edit": instance.can_edit,
            "can_delete": instance.can_delete,
            "can_create_promotion": instance.can_create_promotion,
            "can_wholesale_sale": instance.can_wholesale_sale,
        }
        current_values.update(validated_data)
        _normalize_pointage_only_permissions(current_values)
        for field in current_values:
            if field in validated_data or field in {"is_staff", "can_create_promotion"} or current_values["pointage_only"]:
                validated_data[field] = current_values[field]
        instance = super().update(instance, validated_data)
        _sync_store_memberships(instance, stores_data)
        return instance
