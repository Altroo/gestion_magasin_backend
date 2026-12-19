from django.contrib import admin

from ai_assistant.models import PdfTextTranslation
from gestion_magasin_backend.admin_history import SuperuserMetadataAdmin


@admin.register(PdfTextTranslation)
class PdfTextTranslationAdmin(SuperuserMetadataAdmin):
    fields = readonly_fields = list_display = ("id", "namespace", "language", "status", "attempts", "updated_at")
    list_filter = ("language", "status")
    search_fields = ("namespace",)
