from django.urls import path

from . import views as v

urlpatterns = [
    path("notifications", v.NotificationsView.as_view(), name="notifications"),
    path("notifications/unread-count", v.UnreadCountView.as_view(), name="notifications-unread-count"),
    path("notifications/read-all", v.ReadAllView.as_view(), name="notifications-read-all"),
    path("notifications/<uuid:pk>/read", v.ReadView.as_view(), name="notification-read"),
]
