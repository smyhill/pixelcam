from django.urls import path

from . import views

urlpatterns = [
    path("sessions/", views.register_session),
    path("captures/", views.capture),
    path("sessions/<uuid:session_id>/telemetry/", views.upload_telemetry),
    path("sessions/<uuid:session_id>/complete/", views.complete_session),
]
