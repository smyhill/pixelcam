from django.contrib import admin
from django.contrib.auth import views as auth
from django.urls import include, path

from gallery import accounts, views

admin.site.site_header = "PixelCam administration"

urlpatterns = [
    path("healthz", views.health, name="health"),
    path("api/v1/", include("device_api.urls")),
    path("", views.albums, name="albums"),
    path("highlights/", views.highlights, name="highlights"),
    path("highlights/download.zip", views.highlights_download, name="highlights_download"),
    path("photos/", views.photo_library, name="photo_library"),
    path("sync/", views.sync_status, name="sync_status"),
    path("backups/", views.backups, name="backups"),
    path("backups/download/", views.download_backup, name="download_backup"),
    path("pixel-post/history/", views.pixel_post_history, name="pixel_post_history"),
    path("albums/<uuid:album_id>/", views.album, name="album"),
    path("albums/<uuid:album_id>/download.zip", views.album_download, name="album_download"),
    path("albums/<uuid:album_id>/publish/", views.publication_preview, name="publication_preview"),
    path("albums/<uuid:album_id>/publication/", views.album_publication, name="album_publication"),
    path("albums/<uuid:album_id>/photos/<uuid:photo_id>/review/", views.photo_review, name="photo_review"),
    path("albums/<uuid:album_id>/pixel-post/", views.pixel_post, name="pixel_post"),
    path("albums/<uuid:album_id>/pixel-post/run/", views.run_pixel_post, name="run_pixel_post"),
    path("albums/<uuid:album_id>/pixel-post/cover.jpg", views.pixel_post, {"variant": "cover"},
         name="pixel_post_cover"),
    path("albums/<uuid:album_id>/pixel-post/preview.eml", views.pixel_post, {"variant": "email"},
         name="pixel_post_email"),
    path("albums/<uuid:album_id>/telemetry/", views.telemetry_file, name="telemetry"),
    path("photos/<uuid:photo_id>/", views.photo_file, name="photo"),
    path("photos/<uuid:photo_id>/thumbnail.jpg", views.photo_thumbnail, name="photo_thumbnail"),
    path("photos/<uuid:photo_id>/download/", views.photo_file, {"download": True}, name="download"),
    path("accounts/login/", auth.LoginView.as_view(), name="login"),
    path("accounts/logout/", auth.LogoutView.as_view(), name="logout"),
    path("accounts/invites/", accounts.invite_viewer, name="invite_viewer"),
    path("accounts/invites/cancel/", accounts.cancel_viewer_invite, name="cancel_viewer_invite"),
    path("accounts/viewers/", accounts.manage_viewers, name="manage_viewers"),
    path("accounts/viewers/<int:account_id>/verify-phone/", accounts.verify_viewer_phone, name="verify_viewer_phone"),
    path("accounts/viewers/<int:account_id>/verify-email/", accounts.verify_viewer_email, name="verify_viewer_email"),
    path("accounts/viewers/<int:account_id>/revoke/", accounts.revoke_viewer, name="revoke_viewer"),
    path("accounts/requests/", accounts.viewer_requests, name="viewer_requests"),
    path("accounts/requests/<int:account_id>/", accounts.review_viewer_request, name="review_viewer_request"),
    path("accounts/delivery/", accounts.delivery_preferences, name="delivery_preferences"),
    path("pixel-post/unsubscribe/<str:token>/", accounts.unsubscribe_pixel_post, name="unsubscribe_pixel_post"),
    path("pixel-post/unsubscribe/<str:token>/one-click/", accounts.unsubscribe_pixel_post_one_click,
         name="unsubscribe_pixel_post_one_click"),
    path("join/", accounts.join_gallery, name="join_gallery"),
    path("admin/", admin.site.urls),
]
