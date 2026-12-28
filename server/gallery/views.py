from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from .models import Album, Photo


def visible_albums(user):
    albums = Album.objects.all()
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
@require_safe
def album(request, album_id):
    album = get_object_or_404(
        visible_albums(request.user).prefetch_related("photos"), pk=album_id
    )
    return render(request, "gallery/album.html", {"album": album})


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
