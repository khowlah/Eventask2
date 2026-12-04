import math
import sqlite3
import uuid
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from invoices.db import get_connection

TAX_RATE = Decimal("0.15")
MONEY_QUANT = Decimal("0.01")
DEFAULT_PAGE = 1
DEFAULT_LIMIT = 10
MAX_LIMIT = 100


class ValidationError(Exception):
    """Raised when request payload or query parameters fail validation."""

    def __init__(self, message: str, details: list[dict[str, str]] | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or []


class NotFoundError(Exception):
    """Raised when a requested invoice does not exist."""


def _round_money(value: Decimal) -> Decimal:
    return value.quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)


def _parse_positive_decimal(value: Any, field: str, label: str) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise ValidationError("بيانات غير صالحة", [{"field": field, "message": f"{label} مطلوب"}])

    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValidationError("بيانات غير صالحة", [{"field": field, "message": f"{label} لا يمكن أن يكون فارغاً"}])
        raw = stripped
    elif isinstance(value, (int, float)):
        raw = str(value)
    else:
        raise ValidationError("بيانات غير صالحة", [{"field": field, "message": f"{label} يجب أن يكون رقماً"}])

    try:
        dec = Decimal(raw)
    except InvalidOperation as exc:
        raise ValidationError("بيانات غير صالحة", [{"field": field, "message": f"{label} ليس رقماً صالحاً"}]) from exc

    if not dec.is_finite() or dec <= 0:
        raise ValidationError("بيانات غير صالحة", [{"field": field, "message": f"{label} يجب أن يكون أكبر من صفر"}])

    return dec


def _format_number(value: Any) -> float:
    return float(_round_money(Decimal(str(value))))


def _format_quantity(value: Any) -> float | int:
    dec = Decimal(str(value))
    if dec == dec.to_integral_value():
        return int(dec)
    return float(dec.normalize())


def _serialize_invoice(row: sqlite3.Row, item_rows: list[sqlite3.Row]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "invoice_number": row["invoice_number"],
        "customer_name": row["customer_name"],
        "subtotal": _format_number(row["subtotal"]),
        "tax_rate": float(Decimal(str(row["tax_rate"]))),
        "tax_amount": _format_number(row["tax_amount"]),
        "total": _format_number(row["total"]),
        "created_at": row["created_at"],
        "items": [
            {
                "id": item["id"],
                "item_name": item["item_name"],
                "quantity": _format_quantity(item["quantity"]),
                "unit_price": _format_number(item["unit_price"]),
                "line_total": _format_number(item["line_total"]),
            }
            for item in item_rows
        ],
    }


def _validate_and_compute_invoice(payload: Any) -> tuple[str, list[dict[str, Any]], Decimal, Decimal, Decimal]:
    if not isinstance(payload, dict):
        raise ValidationError("بيانات الفاتورة غير صالحة", [{"field": "body", "message": "يجب إرسال كائن JSON صالح"}])

    errors: list[dict[str, str]] = []

    raw_customer = payload.get("customer_name")
    customer_name = ""
    if not isinstance(raw_customer, str) or not raw_customer.strip():
        errors.append({"field": "customer_name", "message": "اسم الزبون مطلوب ولا يمكن أن يكون فارغاً"})
    else:
        customer_name = raw_customer.strip()

    raw_items = payload.get("items")
    computed_items: list[dict[str, Any]] = []

    if not isinstance(raw_items, list) or len(raw_items) == 0:
        errors.append({"field": "items", "message": "الفاتورة يجب أن تحتوي على بند واحد على الأقل"})
    else:
        for idx, raw_item in enumerate(raw_items):
            prefix = f"items[{idx}]"
            if not isinstance(raw_item, dict):
                errors.append({"field": prefix, "message": "كل بند يجب أن يكون كائن JSON صالح"})
                continue

            raw_name = raw_item.get("item_name")
            if not isinstance(raw_name, str) or not raw_name.strip():
                errors.append({"field": f"{prefix}.item_name", "message": "اسم الصنف مطلوب"})
                item_name = ""
            else:
                item_name = raw_name.strip()

            quantity = None
            try:
                quantity = _parse_positive_decimal(raw_item.get("quantity"), f"{prefix}.quantity", "الكمية")
            except ValidationError as exc:
                errors.extend(exc.details)

            unit_price = None
            try:
                unit_price = _parse_positive_decimal(raw_item.get("unit_price"), f"{prefix}.unit_price", "السعر")
            except ValidationError as exc:
                errors.extend(exc.details)

            if item_name and quantity is not None and unit_price is not None:
                line_total = _round_money(quantity * unit_price)
                computed_items.append(
                    {
                        "item_name": item_name,
                        "quantity": quantity,
                        "unit_price": _round_money(unit_price),
                        "line_total": line_total,
                    }
                )

    if errors:
        raise ValidationError("بيانات الفاتورة غير صالحة", errors)

    subtotal = _round_money(sum((item["line_total"] for item in computed_items), Decimal("0.00")))
    tax_amount = _round_money(subtotal * TAX_RATE)
    total = _round_money(subtotal + tax_amount)
    return customer_name, computed_items, subtotal, tax_amount, total


def _fetch_invoice_by_where(conn: sqlite3.Connection, where_clause: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
    row = conn.execute(f"SELECT * FROM invoices WHERE {where_clause}", params).fetchone()
    if row is None:
        return None
    items = conn.execute(
        "SELECT * FROM invoice_items WHERE invoice_id = ? ORDER BY id ASC",
        (row["id"],),
    ).fetchall()
    return _serialize_invoice(row, items)


def create_invoice(payload: Any, idempotency_key: str | None = None) -> tuple[dict[str, Any], bool]:
    """Validate, compute totals server-side, and persist an invoice.

    Returns (invoice_dict, is_replayed).
    """
    clean_key = idempotency_key.strip() if isinstance(idempotency_key, str) and idempotency_key.strip() else None

    customer_name, items, subtotal, tax_amount, total = _validate_and_compute_invoice(payload)

    with get_connection() as conn:
        if clean_key:
            existing = _fetch_invoice_by_where(conn, "idempotency_key = ?", (clean_key,))
            if existing is not None:
                return existing, True

        temp_number = f"TMP-{uuid.uuid4().hex}"
        try:
            conn.execute("BEGIN IMMEDIATE;")
            cursor = conn.execute(
                """
                INSERT INTO invoices (invoice_number, customer_name, subtotal, tax_rate, tax_amount, total, idempotency_key)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    temp_number,
                    customer_name,
                    str(subtotal),
                    str(TAX_RATE),
                    str(tax_amount),
                    str(total),
                    clean_key,
                ),
            )
            invoice_id = cursor.lastrowid
            invoice_number = f"INV-{invoice_id:06d}"
            conn.execute(
                "UPDATE invoices SET invoice_number = ? WHERE id = ?",
                (invoice_number, invoice_id),
            )
            conn.executemany(
                """
                INSERT INTO invoice_items (invoice_id, item_name, quantity, unit_price, line_total)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (
                        invoice_id,
                        item["item_name"],
                        str(item["quantity"]),
                        str(item["unit_price"]),
                        str(item["line_total"]),
                    )
                    for item in items
                ],
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            if clean_key:
                existing = _fetch_invoice_by_where(conn, "idempotency_key = ?", (clean_key,))
                if existing is not None:
                    return existing, True
            raise

        created = _fetch_invoice_by_where(conn, "id = ?", (invoice_id,))
        assert created is not None
        return created, False


def get_invoice(identifier: str) -> dict[str, Any]:
    """Fetch a single invoice by numeric ID or invoice_number (e.g., INV-000001)."""
    clean_id = identifier.strip()
    if not clean_id:
        raise NotFoundError("الفاتورة غير موجودة")

    with get_connection() as conn:
        if clean_id.isdigit():
            invoice = _fetch_invoice_by_where(conn, "id = ?", (int(clean_id),))
        else:
            invoice = _fetch_invoice_by_where(conn, "UPPER(invoice_number) = UPPER(?)", (clean_id,))

    if invoice is None:
        raise NotFoundError(f"الفاتورة رقم '{clean_id}' غير موجودة")
    return invoice


def _parse_positive_int(raw: str | None, default: int, field: str, max_value: int | None = None) -> int:
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValidationError("معاملات البحث غير صالحة", [{"field": field, "message": f"{field} يجب أن يكون رقماً صحيحاً"}]) from exc
    if value < 1:
        raise ValidationError("معاملات البحث غير صالحة", [{"field": field, "message": f"{field} يجب أن يكون أكبر من أو يساوي 1"}])
    if max_value is not None and value > max_value:
        raise ValidationError("معاملات البحث غير صالحة", [{"field": field, "message": f"{field} لا يمكن أن يتجاوز {max_value}"}])
    return value


def list_invoices(search: str | None = None, page_raw: str | None = None, limit_raw: str | None = None) -> dict[str, Any]:
    """List invoices with optional customer name search and pagination."""
    page = _parse_positive_int(page_raw, DEFAULT_PAGE, "page")
    limit = _parse_positive_int(limit_raw, DEFAULT_LIMIT, "limit", max_value=MAX_LIMIT)
    offset = (page - 1) * limit

    where_sql = ""
    params: list[Any] = []
    if search and search.strip():
        escaped = search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where_sql = "WHERE customer_name LIKE ? ESCAPE '\\'"
        params.append(f"%{escaped}%")

    with get_connection() as conn:
        total_items = conn.execute(f"SELECT COUNT(*) FROM invoices {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM invoices {where_sql} ORDER BY id DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()

        invoice_ids = [row["id"] for row in rows]
        items_by_invoice: dict[int, list[sqlite3.Row]] = {inv_id: [] for inv_id in invoice_ids}
        if invoice_ids:
            placeholders = ",".join("?" for _ in invoice_ids)
            item_rows = conn.execute(
                f"SELECT * FROM invoice_items WHERE invoice_id IN ({placeholders}) ORDER BY id ASC",
                invoice_ids,
            ).fetchall()
            for item in item_rows:
                items_by_invoice[item["invoice_id"]].append(item)

    total_pages = math.ceil(total_items / limit) if total_items > 0 else 0
    return {
        "items": [_serialize_invoice(row, items_by_invoice[row["id"]]) for row in rows],
        "pagination": {
            "page": page,
            "limit": limit,
            "total_items": total_items,
            "total_pages": total_pages,
            "has_next": page < total_pages,
            "has_previous": page > 1 and total_pages > 0,
        },
    }
