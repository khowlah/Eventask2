import tempfile
from pathlib import Path

from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIClient


class InvoiceAPITests(SimpleTestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_invoices.sqlite3"
        self.settings_override = override_settings(
            DATABASES={
                "default": {
                    "ENGINE": "django.db.backends.sqlite3",
                    "NAME": self.db_path,
                }
            }
        )
        self.settings_override.enable()
        self.client = APIClient()

    def tearDown(self):
        self.settings_override.disable()
        self.temp_dir.cleanup()

    def test_create_invoice_calculates_totals_and_ignores_client_numbers(self):
        payload = {
            "customer_name": "أحمد محمد",
            "subtotal": 9999.99,
            "tax_amount": 0,
            "total": 1.00,
            "items": [
                {"item_name": "حليب المراعي", "quantity": 2, "unit_price": 7.50, "line_total": 1.00},
                {"item_name": "أرز بسمتي", "quantity": 1.5, "unit_price": 10.33},
            ],
        }
        response = self.client.post("/api/invoices", data=payload, format="json")
        self.assertEqual(response.status_code, 201)

        data = response.json()
        # 2 * 7.50 = 15.00; 1.5 * 10.33 = 15.495 -> 15.50
        # subtotal = 30.50; tax (15%) = 4.575 -> 4.58; total = 35.08
        self.assertEqual(data["customer_name"], "أحمد محمد")
        self.assertEqual(data["invoice_number"], "INV-000001")
        self.assertEqual(data["subtotal"], 30.50)
        self.assertEqual(data["tax_rate"], 0.15)
        self.assertEqual(data["tax_amount"], 4.58)
        self.assertEqual(data["total"], 35.08)
        self.assertEqual(len(data["items"]), 2)
        self.assertEqual(data["items"][0]["line_total"], 15.00)
        self.assertEqual(data["items"][1]["line_total"], 15.50)

    def test_rejects_invalid_invoices_without_saving(self):
        invalid_payloads = [
            # Negative quantity
            {
                "customer_name": "سعد",
                "items": [{"item_name": "خبز", "quantity": -2, "unit_price": 3}],
            },
            # Zero quantity
            {
                "customer_name": "سعد",
                "items": [{"item_name": "خبز", "quantity": 0, "unit_price": 3}],
            },
            # Empty unit_price
            {
                "customer_name": "سعد",
                "items": [{"item_name": "خبز", "quantity": 1, "unit_price": ""}],
            },
            # Null unit_price
            {
                "customer_name": "سعد",
                "items": [{"item_name": "خبز", "quantity": 1, "unit_price": None}],
            },
            # Empty items list
            {
                "customer_name": "سعد",
                "items": [],
            },
            # Missing customer name
            {
                "customer_name": "   ",
                "items": [{"item_name": "خبز", "quantity": 1, "unit_price": 2}],
            },
        ]

        for payload in invalid_payloads:
            response = self.client.post("/api/invoices", data=payload, format="json")
            self.assertEqual(response.status_code, 400, f"Expected 400 for {payload}")
            body = response.json()
            self.assertIn("error", body)
            self.assertIn("details", body)

        list_response = self.client.get("/api/invoices")
        self.assertEqual(list_response.status_code, 200)
        self.assertEqual(list_response.json()["pagination"]["total_items"], 0)

    def test_get_invoice_by_id_and_invoice_number(self):
        create_resp = self.client.post(
            "/api/invoices",
            data={
                "customer_name": "خالد العتيبي",
                "items": [{"item_name": "ماء", "quantity": 10, "unit_price": 1}],
            },
            format="json",
        )
        self.assertEqual(create_resp.status_code, 201)
        created = create_resp.json()

        by_id = self.client.get(f"/api/invoices/{created['id']}")
        self.assertEqual(by_id.status_code, 200)
        self.assertEqual(by_id.json()["total"], 11.50)

        by_number = self.client.get(f"/api/invoices/{created['invoice_number']}")
        self.assertEqual(by_number.status_code, 200)
        self.assertEqual(by_number.json()["id"], created["id"])

        missing = self.client.get("/api/invoices/INV-999999")
        self.assertEqual(missing.status_code, 404)

    def test_list_invoices_with_search_and_pagination(self):
        customers = ["فهد الحربي", "سارة الدوسري", "فهد الشمري", "نورة القحطاني"]
        for name in customers:
            resp = self.client.post(
                "/api/invoices",
                data={
                    "customer_name": name,
                    "items": [{"item_name": "شاي", "quantity": 1, "unit_price": 10}],
                },
                format="json",
            )
            self.assertEqual(resp.status_code, 201)

        page1 = self.client.get("/api/invoices?page=1&limit=2")
        self.assertEqual(page1.status_code, 200)
        p1_data = page1.json()
        self.assertEqual(len(p1_data["items"]), 2)
        self.assertEqual(p1_data["pagination"]["total_items"], 4)
        self.assertEqual(p1_data["pagination"]["total_pages"], 2)
        self.assertTrue(p1_data["pagination"]["has_next"])
        self.assertFalse(p1_data["pagination"]["has_previous"])

        search_resp = self.client.get("/api/invoices?search=فهد")
        self.assertEqual(search_resp.status_code, 200)
        search_data = search_resp.json()
        self.assertEqual(search_data["pagination"]["total_items"], 2)
        for inv in search_data["items"]:
            self.assertIn("فهد", inv["customer_name"])

        bad_page = self.client.get("/api/invoices?page=0")
        self.assertEqual(bad_page.status_code, 400)

    def test_idempotency_key_prevents_duplicate_invoice(self):
        payload = {
            "customer_name": "عبدالله السالم",
            "items": [{"item_name": "قهوة عربية", "quantity": 1, "unit_price": 40}],
        }
        headers = {"HTTP_IDEMPOTENCY_KEY": "mobile-req-12345"}

        first = self.client.post("/api/invoices", data=payload, format="json", **headers)
        second = self.client.post("/api/invoices", data=payload, format="json", **headers)

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.headers.get("X-Idempotent-Replay"), "true")
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(first.json()["invoice_number"], second.json()["invoice_number"])

        list_resp = self.client.get("/api/invoices")
        self.assertEqual(list_resp.json()["pagination"]["total_items"], 1)
