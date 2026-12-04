from django.http import JsonResponse
from django.urls import include, path


def api_root(request):
    return JsonResponse(
        {
            "service": "API فواتير بقالة النور",
            "status": "running",
            "endpoints": {
                "create_invoice": "POST /api/invoices",
                "list_invoices": "GET /api/invoices?search=&page=1&limit=10",
                "get_invoice": "GET /api/invoices/{id_or_invoice_number}",
            },
        },
        json_dumps_params={"ensure_ascii": False},
    )


urlpatterns = [
    path("", api_root, name="api-root"),
    path("api/", include("invoices.urls")),
]
