from rest_framework import status
from rest_framework.exceptions import ParseError
from rest_framework.response import Response
from rest_framework.views import APIView

from invoices.services import (
    NotFoundError,
    ValidationError,
    create_invoice,
    get_invoice,
    list_invoices,
)


class InvoiceListCreateView(APIView):
    """POST /api/invoices (create) and GET /api/invoices (list with search & pagination)."""

    def post(self, request):
        try:
            payload = request.data
        except ParseError:
            return Response(
                {
                    "error": "تنسيق JSON غير صالح",
                    "details": [{"field": "body", "message": "تعذر قراءة بيانات JSON"}],
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        idempotency_key = request.headers.get("Idempotency-Key")
        try:
            invoice, is_replayed = create_invoice(payload, idempotency_key=idempotency_key)
        except ValidationError as exc:
            return Response(
                {"error": exc.message, "details": exc.details},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if is_replayed:
            return Response(
                invoice,
                status=status.HTTP_200_OK,
                headers={"X-Idempotent-Replay": "true"},
            )
        return Response(invoice, status=status.HTTP_201_CREATED)

    def get(self, request):
        search = request.query_params.get("search")
        page = request.query_params.get("page")
        limit = request.query_params.get("limit")
        try:
            result = list_invoices(search=search, page_raw=page, limit_raw=limit)
        except ValidationError as exc:
            return Response(
                {"error": exc.message, "details": exc.details},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(result, status=status.HTTP_200_OK)


class InvoiceDetailView(APIView):
    """GET /api/invoices/<identifier> (by numeric ID or invoice_number)."""

    def get(self, request, identifier: str):
        try:
            invoice = get_invoice(identifier)
        except NotFoundError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response(invoice, status=status.HTTP_200_OK)
