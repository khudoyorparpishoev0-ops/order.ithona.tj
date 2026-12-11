from django.urls import path

from . import views as v

urlpatterns = [
    path("adjustments", v.AdjustmentsView.as_view(), name="adjustments"),
    path("adjustments/<uuid:pk>", v.AdjustmentView.as_view(), name="adjustment"),
    path("adjustments/<uuid:pk>/approve", v.AdjustmentApproveView.as_view(), name="adjustment-approve"),
    path("adjustments/<uuid:pk>/reject", v.AdjustmentRejectView.as_view(), name="adjustment-reject"),
]
