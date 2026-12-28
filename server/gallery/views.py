import csv

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from .forms import AlbumTitleForm
from .models import Album, Photo, SessionTelemetry
from .permissions import is_owner
from .pixel_post import email_preview, preview_jpeg
from .telemetry import MAX_TELEMETRY_BYTES, chart_data, parse_telemetry


def visible_albums(user):
    albums = Album.objects.filter(ready=True)
    return albums if user.is_staff else albums.filter(published=True)


@never_cache
@login_required
@require_safe
def albums(request):
    return render(
        request, "gallery/albums.html",
        {"albums": visible_albums(request.user).select_related("cover_photo").prefetch_related("photos")},
    )


@never_cache
@login_required
@require_http_methods(["GET", "HEAD", "POST"])
def album(request, album_id):
    album = get_object_or_404(
        visible_albums(request.user).select_related("telemetry").prefetch_related("photos"),
        pk=album_id,
    )
    title_form = None
    if request.method == "POST":
        if not request.user.is_staff:
            raise PermissionDenied
        title_form = AlbumTitleForm(request.POST)
        if title_form.is_valid():
            album.title = title_form.cleaned_data["title"]
            album.save(update_fields=["title"])
            return redirect("album", album_id=album.pk)
    elif request.user.is_staff:
        title_form = AlbumTitleForm(instance=album)
    telemetry = None
    has_telemetry = hasattr(album, "telemetry")
    if has_telemetry:
        try:
            with album.telemetry.file_path.open("rb") as source:
                telemetry = chart_data(*parse_telemetry(source.read(MAX_TELEMETRY_BYTES + 1)))
        except (OSError, ValueError, csv.Error):
            pass
    return render(request, "gallery/album.html", {
        "album": album, "title_form": title_form, "telemetry": telemetry,
        "has_telemetry": has_telemetry,
    })


@never_cache
@login_required
@require_POST
def album_publication(request, album_id):
    if not is_owner(request.user):
        raise PermissionDenied
    album = get_object_or_404(visible_albums(request.user), pk=album_id)
    action = request.POST.get("action")
    if action not in {"publish", "unpublish"}:
        return HttpResponseBadRequest("Unknown publication action.")
    album.published = action == "publish"
    album.save(update_fields=["published"])
    return redirect("album", album_id=album.pk)


@never_cache
@login_required
@require_POST
def photo_review(request, album_id, photo_id):
    if not request.user.is_staff:
        raise PermissionDenied
    album = get_object_or_404(visible_albums(request.user), pk=album_id)
    photo = get_object_or_404(album.photos, pk=photo_id)
    action = request.POST.get("action")
    if action == "cover":
        album.cover_photo = photo
        album.save(update_fields=["cover_photo"])
    elif action in {"favorite", "unfavorite"}:
        photo.is_favorite = action == "favorite"
        photo.save(update_fields=["is_favorite"])
    else:
        return HttpResponseBadRequest("Unknown photo review action.")
    album_url = reverse("album", args=[album.pk])
    return redirect(f"{album_url}#photo-{photo.pk}")


@never_cache
@login_required
@require_safe
def pixel_post(request, album_id, variant="page"):
    if not request.user.is_staff:
        raise PermissionDenied
    album = get_object_or_404(visible_albums(request.user).select_related("cover_photo"), pk=album_id)
    jpeg = preview_jpeg(album.display_cover)
    if variant == "cover":
        if jpeg is None:
            raise Http404("No cover photo available for preview")
        return HttpResponse(jpeg, content_type="image/jpeg")

    album_url = request.build_absolute_uri(reverse("album", args=[album.pk]))
    title = " ".join(album.title.split())
    subject = "Pixel went for a walk!"
    email_intro = "Come see what Pixel saw along the way."
    email_link_text = "See the walk photos"
    context = {
        "album": album,
        "album_url": album_url,
        "album_title": title,
        "subject": subject,
        "email_intro": email_intro,
        "email_link_text": email_link_text,
        "email_text": f"{email_intro}\n\n{email_link_text}\n{album_url}",
        "mms_caption": f"{subject} Take a peek.",
        "cover_url": reverse("pixel_post_cover", args=[album.pk]) if jpeg else None,
    }
    if variant == "email":
        return HttpResponse(
            email_preview(context, jpeg), content_type="message/rfc822",
            headers={"Content-Disposition": 'attachment; filename="pixel-post-preview.eml"'},
        )
    return render(request, "gallery/pixel_post.html", context)


@never_cache
@login_required
@require_safe
def photo_file(request, photo_id, download=False):
    photo = get_object_or_404(
        Photo.objects.select_related("album"),
        pk=photo_id,
        album__in=visible_albums(request.user),
    )
    try:
        image = photo.file_path.open("rb")
    except FileNotFoundError as error:
        raise Http404("Photo file unavailable") from error
    return FileResponse(
        image, content_type="image/jpeg", as_attachment=download, filename=photo.filename
    )

@never_cache
@login_required
@require_safe
def telemetry_file(request, album_id):
    telemetry = get_object_or_404(
        SessionTelemetry, pk=album_id, album__in=visible_albums(request.user),
    )
    try:
        source = telemetry.file_path.open("rb")
    except FileNotFoundError as error:
        raise Http404("Telemetry file unavailable") from error
    return FileResponse(
        source, content_type="text/csv", as_attachment=True, filename=f"{album_id}-heart-rate.csv"
    )
