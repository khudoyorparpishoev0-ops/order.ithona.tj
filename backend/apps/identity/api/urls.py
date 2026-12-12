from django.urls import path

from . import views

urlpatterns = [
    path("auth/csrf", views.CsrfView.as_view(), name="auth-csrf"),
    path("auth/login", views.LoginView.as_view(), name="auth-login"),
    path("auth/logout", views.LogoutView.as_view(), name="auth-logout"),
    path("auth/me", views.MeView.as_view(), name="auth-me"),
    path("auth/change-password", views.ChangePasswordView.as_view(), name="auth-change-password"),
    path("auth/2fa/setup", views.MFASetupView.as_view(), name="auth-2fa-setup"),
    path("auth/2fa/confirm", views.MFAConfirmView.as_view(), name="auth-2fa-confirm"),
    path("auth/2fa/verify", views.MFAVerifyView.as_view(), name="auth-2fa-verify"),
    path("auth/2fa/step-up", views.MFAStepUpView.as_view(), name="auth-2fa-step-up"),
    path("auth/2fa/recovery-codes/regenerate", views.RecoveryCodesRegenerateView.as_view(),
         name="auth-2fa-recovery-regenerate"),
    path("auth/sessions", views.SessionListView.as_view(), name="auth-sessions"),
    path("auth/sessions/<uuid:session_id>/terminate", views.SessionTerminateView.as_view(),
         name="auth-session-terminate"),
    path("users", views.UserListView.as_view(), name="users"),
    path("users/<uuid:user_id>", views.UserDetailView.as_view(), name="user-detail"),
    path("users/<uuid:user_id>/login-attempts", views.UserLoginAttemptsView.as_view(), name="user-login-attempts"),
    path("users/<uuid:user_id>/<slug:action>", views.UserActionView.as_view(), name="user-action"),
    path("security/login-attempts", views.LoginAttemptListView.as_view(), name="security-login-attempts"),
]
