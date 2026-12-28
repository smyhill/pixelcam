from django.contrib import admin, messages
from django.db import transaction
from django.utils import timezone

from .models import Album, DeliveryPreferences
from .outbox import set_album_publication


@admin.register(Album)
class AlbumAdmin(admin.ModelAdmin):
    list_display = ("title", "id", "imported_at", "published")
    readonly_fields = ("id", "imported_at", "duration_ms", "ready", "share_telemetry_chart", "share_telemetry_csv")

    def save_model(self, request, obj, form, change):
        if "title" in form.changed_data:
            obj.save(update_fields=["title"])
        if "published" in form.changed_data:
            set_album_publication(obj.pk, obj.published)

    def get_queryset(self, request):
        return super().get_queryset(request).filter(ready=True)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(DeliveryPreferences)
class DeliveryPreferencesAdmin(admin.ModelAdmin):
    list_display = ("user", "phone", "phone_consented_at", "phone_verified_at")
    readonly_fields = ("user", "email", "phone", "phone_consented_at", "phone_verified_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description="Verify one selected phone after confirming it with the viewer")
    @transaction.atomic
    def verify_phone(self, request, queryset):
        if queryset.count() != 1:
            self.message_user(request, "Select one confirmed phone.", messages.ERROR)
            return
        preference = queryset.select_for_update().get()
        verified = DeliveryPreferences.objects.filter(phone=preference.phone, phone_verified_at__isnull=False)
        if not preference.phone or not preference.phone_consented_at or verified.exclude(pk=preference.pk).exists():
            self.message_user(request, "The number needs opt-in or already belongs to another verified viewer.", messages.ERROR)
            return
        preference.phone_verified_at = timezone.now()
        preference.save(update_fields=["phone_verified_at"])
        self.message_user(request, "Phone verified for future Pixel Post texts.", messages.SUCCESS)

    actions = [verify_phone]
