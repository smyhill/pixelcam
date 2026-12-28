from django.contrib.admin import AdminSite
from django.contrib.admin.apps import AdminConfig

from gallery.permissions import is_owner


class OwnerAdminSite(AdminSite):
    def has_permission(self, request):
        return super().has_permission(request) and is_owner(request.user)


class OwnerAdminConfig(AdminConfig):
    default_site = "admin_config.OwnerAdminSite"
