from django.urls import re_path

from invoices.views import InvoiceDetailView, InvoiceListCreateView

urlpatterns = [
    re_path(r"^invoices/?$", InvoiceListCreateView.as_view(), name="invoice-list-create"),
    re_path(r"^invoices/(?P<identifier>[^/]+)/?$", InvoiceDetailView.as_view(), name="invoice-detail"),
]
