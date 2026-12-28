from django.conf import settings


def is_owner(user):
    owner_id = settings.PIXELCAM_OWNER_USER_ID
    return (owner_id is not None and user.pk == owner_id
            and user.is_active and user.is_staff and user.is_superuser)


def owner_context(request):
    return {"is_pixelcam_owner": is_owner(request.user)}
