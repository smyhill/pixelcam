from django.contrib import admin
from django.contrib.auth import views as auth
from django.urls import include, path

from gallery import views

admin.site.site_header = "PixelCam administration"

urlpatterns = [
    path("api/v1/", include("device_api.urls")),
    path("", views.albums, name="albums"),
    path("albums/<uuid:album_id>/", views.album, name="album"),
    path("albums/<uuid:album_id>/publication/", views.album_publication, name="album_publication"),
    path("albums/<uuid:album_id>/photos/<uuid:photo_id>/review/", views.photo_review, name="photo_review"),
    path("albums/<uuid:album_id>/telemetry/", views.telemetry_file, name="telemetry"),
    path("photos/<uuid:photo_id>/", views.photo_file, name="photo"),
    path("photos/<uuid:photo_id>/download/", views.photo_file, {"download": True}, name="download"),
    path("accounts/login/", auth.LoginView.as_view(), name="login"),
    path("accounts/logout/", auth.LogoutView.as_view(), name="logout"),
    path("admin/", admin.site.urls),
]
