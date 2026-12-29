from django.contrib import admin, messages
from django.core.exceptions import ValidationError

from .models import Album, DeliveryPreferences
from .outbox import set_album_publication, verify_delivery_phone
from .permissions import is_owner


@admin.register(Album)
class AlbumAdmin(admin.ModelAdmin):
    list_display = ("title", "id", "imported_at", "published")
    exclude = ("walk_note",)
    readonly_fields = ("id", "imported_at", "duration_ms", "ready", "share_telemetry_chart", "share_telemetry_csv")

    def save_model(self, request, obj, form, change):
        if "title" in form.changed_data:
            obj.save(update_fields=["title"])
        if "published" in form.changed_data:
            set_album_publication(obj.pk, obj.published)

    def get_queryset(self, request):
        albums = super().get_queryset(request).filter(ready=True)
        return albums if is_owner(request.user) else albums.filter(test_walk=False)

    def get_readonly_fields(self, request, obj=None):
        return (*self.readonly_fields, "published") if obj and obj.test_walk else self.readonly_fields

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
    def verify_phone(self, request, queryset):
        if queryset.count() != 1:
            self.message_user(request, "Select one confirmed phone.", messages.ERROR)
            return
        try:
            verify_delivery_phone(queryset)
        except DeliveryPreferences.DoesNotExist:
            self.message_user(request, "This viewer has no delivery preferences.", messages.ERROR)
        except ValidationError as error:
            self.message_user(request, error.messages[0], messages.ERROR)
        else:
            self.message_user(request, "Phone verified for future Pixel Post texts.", messages.SUCCESS)

    actions = [verify_phone]
