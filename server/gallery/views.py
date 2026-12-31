import csv
from contextlib import ExitStack
from datetime import timedelta
import sqlite3

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, OuterRef, Prefetch, Q, Subquery
from django.db.models.functions import Coalesce
from django.http import FileResponse, Http404, HttpResponse, HttpResponseBadRequest, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from device_api.models import Device, Transfer

from .album_download import build_album_zip
from .backup import GalleryExport
from .capture_dates import journal_time, suggested_walk_title
from .cover_suggestions import recommend_frames, suggest_cover
from .forms import AlbumTitleForm, AlbumWalkNoteForm
from .models import Album, Photo, PixelPostDryRun, SessionTelemetry
from .outbox import MANUAL_RETRY, publication_notification_counts, run_album_dry_runs, set_album_publication
from .permissions import is_owner
from .pixel_post import email_preview, message_context, owner_review_text, preview_jpeg, viewer_text
from .telemetry import MAX_TELEMETRY_BYTES, chart_data, parse_telemetry


@never_cache
@require_safe
def health(request):
    return HttpResponse("ok\n", content_type="text/plain")


def visible_albums(user):
    albums = Album.objects.filter(ready=True)
    if not is_owner(user):
        albums = albums.filter(test_walk=False)
    return albums if user.is_staff else albums.filter(published=True)


def visible_photos(photos, user):
    return photos if is_owner(user) else photos.filter(is_hidden=False)


def accessible_photos(user):
    photos = Photo.objects.select_related("album").filter(album__in=visible_albums(user))
    return visible_photos(photos, user)


def album_photo_groups(photos, *, favorites_only):
    events = {}
    for photo in photos:
        events.setdefault(photo.event_id, []).append(photo)

    groups = []
    burst_number = 0
    for frames in events.values():
        is_burst = len(frames) > 1 or frames[0].burst_index > 0
        if is_burst:
            burst_number += 1
        displayed = [photo for photo in frames if not favorites_only or photo.is_favorite]
        if not displayed:
            continue
        if is_burst:
            displayed.sort(key=lambda photo: (photo.burst_index, photo.offset_ms, photo.pk))
            groups.append({"burst": burst_number, "photos": displayed})
        elif groups and groups[-1]["burst"] is None:
            groups[-1]["photos"].extend(displayed)
        else:
            groups.append({"burst": None, "photos": displayed})
    return groups


def album_photo_context(album, user, photos, *, favorites_only):
    photos = list(photos)
    hidden_count = sum(photo.is_hidden for photo in photos)
    groups = album_photo_groups(photos, favorites_only=favorites_only)
    if is_owner(user) and not album.published and not favorites_only:
        recommend_frames(groups)
    favorites = [photo for photo in photos if photo.is_favorite]
    return {
        "album": album, "photos": favorites if favorites_only else photos,
        "photo_groups": groups,
        "visible_photo_count": len(photos) - hidden_count, "hidden_photo_count": hidden_count,
        "has_visible_favorites": any(not photo.is_hidden for photo in favorites),
        "favorites_only": favorites_only, "show_photo_filter": bool(favorites) or favorites_only,
        "can_review_photos": user.is_staff, "can_change_visibility": is_owner(user) and not album.published,
    }


@never_cache
@login_required
@require_safe
def albums(request):
    visible_covers = Prefetch("photos", queryset=Photo.objects.filter(is_hidden=False), to_attr="visible_photo_list")
    albums = visible_albums(request.user).select_related("cover_photo", "transfer").defer(
        "transfer__completion",
    ).prefetch_related(visible_covers)
    drafts = []
    test_walks = []
    if is_owner(request.user):
        unpublished = albums.filter(published=False).annotate(
            hidden_photo_count=Count("photos", filter=Q(photos__is_hidden=True)),
        ).order_by("-imported_at", "id")
        for album in unpublished:
            if album.test_walk:
                test_walks.append(album)
            else:
                drafts.append(album)
        albums = albums.filter(published=True)
    dated = [(album, album.capture_time) for album in albums]
    dated.sort(key=lambda item: item[1] or item[0].imported_at, reverse=True)
    by_month = {}
    labels = {}
    for album, stamp in dated:
        month = "unknown"
        if stamp:
            local = journal_time(stamp)
            month = local.strftime("%Y-%m")
            labels[month] = local.strftime("%B %Y")
        by_month.setdefault(month, []).append(album)
    months = sorted(labels.items(), reverse=True)
    if months and "unknown" in by_month:
        months.append(("unknown", "Capture date unknown"))
    requested = request.GET.get("month", "")
    selected = requested if requested in dict(months) else ""
    shown = by_month[selected] if selected else [album for album, _ in dated]
    return render(request, "gallery/albums.html", {
        "albums": shown, "drafts": drafts, "test_walks": test_walks, "has_drafts": bool(drafts or test_walks),
        "capture_months": months, "selected_month": selected,
    })


@never_cache
@login_required
@require_safe
def photo_library(request):
    photos = accessible_photos(request.user).order_by("-album__imported_at", "-offset_ms", "-burst_index", "id")
    page = Paginator(photos, 72).get_page(request.GET.get("page"))
    return render(request, "gallery/photo_library.html", {"photos": page, "can_review_drafts": is_owner(request.user)})


@never_cache
@login_required
@require_safe
def sync_status(request):
    if not is_owner(request.user):
        raise PermissionDenied
    history = Transfer.objects.filter(device_id=OuterRef("pk"))
    devices = Device.objects.defer("token_digest").annotate(
        latest_firmware=Subquery(history.order_by("-album__imported_at").values("firmware_version")[:1]),
        last_success=Subquery(history.filter(album__ready=True, completion__isnull=False)
                              .order_by("-last_activity_at").values("last_activity_at")[:1]),
        pending=Count("transfer", filter=Q(transfer__album__ready=False)),
    ).order_by("-enabled", "name", "id")
    transfers = Transfer.objects.select_related("album", "device").defer("completion", "device__token_digest").annotate(
        photo_count=Count("album__photos"),
        last_upload_at=Coalesce("last_activity_at", "album__imported_at"),
    ).order_by("-last_upload_at", "album_id")
    page = Paginator(transfers, 25).get_page(request.GET.get("page"))
    return render(request, "gallery/sync_status.html", {
        "devices": devices, "transfers": page, "recent_upload_cutoff": timezone.now() - timedelta(minutes=5),
    })


@never_cache
@login_required
@require_safe
def backups(request):
    if not is_owner(request.user):
        raise PermissionDenied
    return render(request, "gallery/backups.html")


@never_cache
@login_required
@require_POST
def download_backup(request):
    if not is_owner(request.user):
        raise PermissionDenied
    try:
        export = GalleryExport(request.user.pk)
    except (OSError, sqlite3.Error, ValueError):
        return render(request, "gallery/backups.html", {"backup_failed": True}, status=503)
    stamp = timezone.now().strftime("%Y%m%d-%H%M%SZ")
    return StreamingHttpResponse(export, content_type="application/x-tar", headers={
        "Content-Disposition": f'attachment; filename="pixelcam-backup-{stamp}.tar"',
    })


@never_cache
@login_required
@require_http_methods(["GET", "HEAD", "POST"])
def album(request, album_id):
    open_photo_review = request.GET.get("review") == "1"
    if open_photo_review and not is_owner(request.user):
        raise PermissionDenied
    album_photos = Prefetch("photos", queryset=visible_photos(Photo.objects.all(), request.user))
    album = get_object_or_404(
        visible_albums(request.user).select_related("telemetry", "transfer").defer("transfer__completion")
        .prefetch_related(album_photos),
        pk=album_id,
    )
    owner = is_owner(request.user)
    title_form = AlbumTitleForm(instance=album) if request.user.is_staff else None
    walk_note_form = AlbumWalkNoteForm(instance=album) if owner and not album.published else None
    if request.method == "POST":
        if request.POST.get("action") == "save_walk_note":
            if not owner:
                raise PermissionDenied
            if walk_note_form is None:
                return HttpResponseBadRequest("Return the album to draft to edit its walk note.")
            walk_note_form = AlbumWalkNoteForm(request.POST, instance=album)
            if walk_note_form.is_valid():
                updated = Album.objects.filter(pk=album.pk, ready=True, published=False).update(
                    walk_note=walk_note_form.cleaned_data["walk_note"],
                )
                if not updated:
                    return HttpResponseBadRequest("Return the album to draft to edit its walk note.")
                return redirect(reverse("album", args=[album.pk]) + "#walk-note")
        else:
            if not request.user.is_staff:
                raise PermissionDenied
            title_form = AlbumTitleForm(request.POST)
            if title_form.is_valid():
                album.title = title_form.cleaned_data["title"]
                album.save(update_fields=["title"])
                return redirect("album", album_id=album.pk)
    telemetry = None
    has_telemetry = hasattr(album, "telemetry")
    show_telemetry_chart = has_telemetry and (request.user.is_staff or album.share_telemetry_chart)
    can_download_telemetry = has_telemetry and (request.user.is_staff or album.share_telemetry_csv)
    if show_telemetry_chart:
        try:
            with album.telemetry.file_path.open("rb") as source:
                kind, readings = parse_telemetry(source.read(MAX_TELEMETRY_BYTES + 1))
            telemetry = chart_data(kind, readings, album.photos.all())
        except (OSError, ValueError, csv.Error):
            pass
    photos_context = album_photo_context(album, request.user, album.photos.all(),
                                         favorites_only=request.GET.get("photos") == "favorites")
    requested_photo_id = request.GET.get("photo")
    open_photo_id = next((photo.pk for photo in photos_context["photos"] if str(photo.pk) == requested_photo_id), None)
    album_path = reverse("album", args=[album.pk])
    share_url = settings.INVITE_BASE_URL + album_path if settings.INVITE_BASE_URL else request.build_absolute_uri(album_path)
    review_draft = photos_context["can_change_visibility"]
    cover_requested = review_draft and request.GET.get("cover") == "suggest"
    return render(request, "gallery/album.html", {
        **photos_context,
        "cover_suggestion_requested": cover_requested,
        "cover_suggestion": suggest_cover(album.photos.all()) if cover_requested else None,
        "title_form": title_form, "walk_note_form": walk_note_form,
        "walk_note": album.walk_note if album.published or owner else "",
        "telemetry": telemetry,
        "suggested_title": suggested_walk_title(album.capture_time) if review_draft and not album.test_walk else None,
        "show_telemetry_chart": show_telemetry_chart, "can_download_telemetry": can_download_telemetry,
        "open_photo_review": open_photo_review and not album.published,
        "open_photo_id": open_photo_id, "share_url": share_url if album.published else None,
    })


@never_cache
@login_required
@require_safe
def publication_preview(request, album_id):
    if not is_owner(request.user):
        raise PermissionDenied
    album = get_object_or_404(Album.objects.select_related("cover_photo", "telemetry"),
                              pk=album_id, ready=True, published=False, test_walk=False)
    cover = album.display_cover
    counts = album.photos.aggregate(visible=Count("pk", filter=Q(is_hidden=False)),
                                   hidden=Count("pk", filter=Q(is_hidden=True)))
    email_count, text_count = publication_notification_counts(album, cover)
    return render(request, "gallery/publication_preview.html", {
        "album": album, "cover": cover, "photo_counts": counts, "has_telemetry": hasattr(album, "telemetry"),
        "email_count": email_count, "text_count": text_count,
    })


@never_cache
@login_required
@require_POST
def album_publication(request, album_id):
    if not is_owner(request.user):
        raise PermissionDenied
    action = request.POST.get("action")
    if action not in {"publish", "publish_quietly", "unpublish"}:
        return HttpResponseBadRequest("Unknown publication action.")
    published = action != "unpublish"
    telemetry_sharing = tuple(request.POST.get(field) == "on" for field in (
        "share_telemetry_chart", "share_telemetry_csv",
    )) if published else None
    try:
        set_album_publication(album_id, published, telemetry_sharing=telemetry_sharing,
                              notify_viewers=action == "publish")
    except Album.DoesNotExist as error:
        raise Http404 from error
    except ValidationError as error:
        return HttpResponseBadRequest(error.messages[0])
    return redirect("album", album_id=album_id)


@never_cache
@login_required
@require_POST
@transaction.atomic
def photo_review(request, album_id, photo_id):
    if not request.user.is_staff:
        raise PermissionDenied
    review_view = request.POST.get("view")
    from_library = review_view == "library"
    from_viewer = review_view in {"library", "viewer"}
    if from_viewer and not is_owner(request.user):
        raise PermissionDenied
    album = get_object_or_404(visible_albums(request.user).select_for_update(), pk=album_id)
    if from_viewer and album.published:
        return HttpResponseBadRequest("Return the album to draft to review it in the photo viewer.")
    photo = get_object_or_404(visible_photos(album.photos, request.user), pk=photo_id)
    action = request.POST.get("action")
    if action == "cover":
        if photo.is_hidden:
            return HttpResponseBadRequest("Show this photo before setting it as the cover.")
        album.cover_photo = photo
        album.save(update_fields=["cover_photo"])
    elif action in {"favorite", "unfavorite"}:
        photo.is_favorite = action == "favorite"
        photo.save(update_fields=["is_favorite"])
    elif action in {"hide", "show"}:
        if not is_owner(request.user):
            raise PermissionDenied
        if album.published:
            return HttpResponseBadRequest("Return the album to draft to change which photos are shared.")
        photo.is_hidden = action == "hide"
        photo.save(update_fields=["is_hidden"])
        if photo.is_hidden and album.cover_photo_id == photo.pk:
            album.cover_photo = None
            album.save(update_fields=["cover_photo"])
    else:
        return HttpResponseBadRequest("Unknown photo review action.")
    favorites_only = request.POST.get("photos") == "favorites"
    if request.headers.get("Accept") == "application/json":
        if from_library:
            tile = render_to_string("gallery/photo_library_tile.html", {"photo": photo, "can_review_drafts": True},
                                    request=request)
            cover_url = reverse("photo", args=[album.cover_photo_id]) if album.cover_photo_id else None
            return JsonResponse({"tile": tile, "cover_url": cover_url})
        context = album_photo_context(album, request.user, visible_photos(album.photos.all(), request.user),
                                      favorites_only=favorites_only)
        return JsonResponse({
            "photos": render_to_string("gallery/album_photos.html", context, request=request),
            "count": render_to_string("gallery/album_photo_count.html", context, request=request),
        })
    if from_library:
        return redirect("photo_library")
    album_url = reverse("album", args=[album.pk])
    if favorites_only:
        album_url += "?photos=favorites"
        if action == "unfavorite":
            return redirect(f"{album_url}#album-photos")
    return redirect(f"{album_url}#photo-{photo.pk}")


@never_cache
@login_required
@require_safe
def pixel_post_history(request):
    if not is_owner(request.user):
        raise PermissionDenied
    jobs = PixelPostDryRun.objects.select_related("album", "viewer").only(
        "album__title", "viewer__username", "channel", "status", "attempts", "queued_at", "live_sms", "live_email",
    ).order_by("-queued_at", "-pk")
    return render(request, "gallery/pixel_post_history.html", {
        "jobs": Paginator(jobs, 25).get_page(request.GET.get("page")),
        "live_sms_enabled": bool(settings.PIXELCAM_TEXTBELT_KEY),
        "live_email_enabled": settings.PIXELCAM_EMAIL_ENABLED,
    })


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

    album_path = reverse("album", args=[album.pk])
    album_url = settings.INVITE_BASE_URL + album_path if settings.INVITE_BASE_URL else request.build_absolute_uri(album_path)
    context = message_context(album, album_url)
    if variant == "email":
        return HttpResponse(
            email_preview(context, jpeg), content_type="message/rfc822",
            headers={"Content-Disposition": 'attachment; filename="pixel-post-preview.eml"'},
        )
    context["cover_url"] = reverse("pixel_post_cover", args=[album.pk]) if jpeg else None
    context["viewer_sms"] = viewer_text(album_url)
    context["live_sms_enabled"] = bool(settings.PIXELCAM_TEXTBELT_KEY)
    context["live_email_enabled"] = settings.PIXELCAM_EMAIL_ENABLED
    if is_owner(request.user):
        jobs = list(album.pixel_post_dry_runs.select_related("viewer").order_by("viewer__username", "channel"))
        context["outbox_jobs"] = jobs
        context["outbox_pending"] = any(
            not job.live_delivery and job.status in (PixelPostDryRun.Status.QUEUED, *MANUAL_RETRY) for job in jobs
        )
        if any(job.channel == PixelPostDryRun.Channel.REVIEW_SMS for job in jobs):
            review_url = settings.PUBLIC_BASE_URL.rstrip("/") + reverse("album", args=[album.pk])
            context["owner_review_sms"] = owner_review_text(review_url)
    return render(request, "gallery/pixel_post.html", context)


@never_cache
@login_required
@require_POST
def run_pixel_post(request, album_id):
    if not is_owner(request.user):
        raise PermissionDenied
    try:
        run_album_dry_runs(album_id, settings.PUBLIC_BASE_URL)
    except Album.DoesNotExist as error:
        raise Http404 from error
    return redirect("pixel_post", album_id=album_id)


@never_cache
@login_required
@require_safe
def album_download(request, album_id):
    albums = visible_albums(request.user)
    album = get_object_or_404(albums, pk=album_id)
    selection = request.GET.get("photos", "all")
    if selection not in ("all", "favorites"):
        return HttpResponseBadRequest("Choose all visible photos or favorites.")

    photos = album.photos.filter(album__in=albums, is_hidden=False)
    if selection == "favorites":
        photos = photos.filter(is_favorite=True)
    title = slugify(album.title, allow_unicode=True) or "pixelcam-album"
    suffix = "-favorites" if selection == "favorites" else ""
    return _download_selection(photos, f"{title}{suffix}.zip", albums=albums, album_id=album_id)


def _highlights():
    # Everyone sees the same published collection, including the owner.
    return Photo.objects.filter(album__ready=True, album__published=True, album__test_walk=False,
                                is_hidden=False, is_favorite=True).order_by("-album__imported_at", "album_id",
                                                                           "offset_ms", "burst_index", "id")


@never_cache
@login_required
@require_safe
def highlights(request):
    photos = list(_highlights().select_related("album"))
    return render(request, "gallery/highlights.html", {
        "photos": photos, "walk_count": len({photo.album_id for photo in photos}), "slideshow": len(photos) > 1,
    })


@never_cache
@login_required
@require_safe
def highlights_download(request):
    return _download_selection(_highlights(), "pixel-highlights.zip")


def _download_selection(photos, filename, *, albums=None, album_id=None):
    selected = list(photos.only("id", "album_id"))
    if not selected:
        raise Http404("No visible photos in this selection.")

    try:
        archive = build_album_zip(selected)
    except OSError:
        return HttpResponse("The album ZIP is temporarily unavailable.", content_type="text/plain", status=503)
    with ExitStack() as cleanup:
        cleanup.callback(archive.close)
        if list(photos.values_list("pk", flat=True)) != [photo.pk for photo in selected]:
            if albums is not None and not albums.filter(pk=album_id).exists():
                raise Http404
            return HttpResponse("The photo selection changed. Try downloading the ZIP again.",
                                content_type="text/plain", status=409)
        response = FileResponse(archive, content_type="application/zip", as_attachment=True, filename=filename)
        cleanup.pop_all()  # FileResponse closes the archive after streaming.
    return response


@never_cache
@login_required
@require_safe
def photo_file(request, photo_id, download=False):
    photo = get_object_or_404(accessible_photos(request.user), pk=photo_id)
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
def photo_thumbnail(request, photo_id):
    photo = get_object_or_404(accessible_photos(request.user), pk=photo_id)
    jpeg = preview_jpeg(photo, max_size=(384, 384))
    if jpeg is None:
        raise Http404("Photo thumbnail unavailable")
    return HttpResponse(jpeg, content_type="image/jpeg")


@never_cache
@login_required
@require_safe
def telemetry_file(request, album_id):
    albums = visible_albums(request.user)
    if not request.user.is_staff:
        albums = albums.filter(share_telemetry_csv=True)
    telemetry = get_object_or_404(
        SessionTelemetry, pk=album_id, album__in=albums,
    )
    try:
        source = telemetry.file_path.open("rb")
    except FileNotFoundError as error:
        raise Http404("Telemetry file unavailable") from error
    return FileResponse(
        source, content_type="text/csv", as_attachment=True, filename=f"{album_id}-heart-rate.csv"
    )
