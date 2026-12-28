from django.contrib import admin

from .models import Album
from .outbox import set_album_publication


@admin.register(Album)
class AlbumAdmin(admin.ModelAdmin):
    list_display = ("title", "id", "imported_at", "published")
    readonly_fields = ("id", "imported_at", "duration_ms", "ready")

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
