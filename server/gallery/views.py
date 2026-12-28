from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from .forms import AlbumTitleForm
from .models import Album, Photo


def visible_albums(user):
    albums = Album.objects.filter(ready=True)
    return albums if user.is_staff else albums.filter(published=True)


@never_cache
@login_required
@require_safe
def albums(request):
    return render(
        request, "gallery/albums.html",
        {"albums": visible_albums(request.user).prefetch_related("photos")},
    )


@never_cache
@login_required
@require_http_methods(["GET", "HEAD", "POST"])
def album(request, album_id):
    album = get_object_or_404(
        visible_albums(request.user).prefetch_related("photos"), pk=album_id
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
    return render(request, "gallery/album.html", {"album": album, "title_form": title_form})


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
