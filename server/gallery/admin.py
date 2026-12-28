from django.contrib import admin

from .models import Album


@admin.register(Album)
class AlbumAdmin(admin.ModelAdmin):
    list_display = ("title", "id", "imported_at", "published")
    readonly_fields = ("id", "imported_at", "duration_ms")

    def get_queryset(self, request):
        return super().get_queryset(request).filter(ready=True)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
