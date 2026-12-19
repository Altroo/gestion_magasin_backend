from django.contrib import admin

from gestion_magasin_backend.admin_history import SuperuserMetadataAdmin
from chat_ai.models import AuditEvent, Conversation, Feedback, InferenceLease, KnowledgeDocument, Message, PendingAction


@admin.register(Conversation)
class ConversationAdmin(SuperuserMetadataAdmin):
    fields = readonly_fields = list_display = ("id", "user", "application", "created_at", "expires_at")
    list_select_related = ("user",)


@admin.register(Message)
class MessageAdmin(SuperuserMetadataAdmin):
    fields = readonly_fields = list_display = ("id", "conversation", "role", "created_at")
    list_filter = ("role",)


@admin.register(KnowledgeDocument)
class KnowledgeDocumentAdmin(SuperuserMetadataAdmin):
    fields = readonly_fields = list_display = ("document_id", "title", "application_id", "sensitivity", "updated_at")
    search_fields = ("title", "document_id")


@admin.register(AuditEvent)
class AuditEventAdmin(SuperuserMetadataAdmin):
    fields = readonly_fields = list_display = ("tool", "outcome", "resource", "record_id", "user", "created_at")
    list_filter = ("outcome", "resource")
    list_select_related = ("user",)


@admin.register(InferenceLease)
class InferenceLeaseAdmin(SuperuserMetadataAdmin):
    fields = readonly_fields = list_display = ("name", "expires_at")


@admin.register(Feedback)
class FeedbackAdmin(SuperuserMetadataAdmin):
    fields = readonly_fields = list_display = ("id", "user", "helpful", "created_at")
    list_filter = ("helpful",)
    list_select_related = ("user",)


@admin.register(PendingAction)
class PendingActionAdmin(SuperuserMetadataAdmin):
    fields = readonly_fields = list_display = ("id", "user", "resource", "operation", "expires_at", "consumed_at")
    list_filter = ("operation", "resource")
    list_select_related = ("user",)
