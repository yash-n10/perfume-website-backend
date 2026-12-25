from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import auth, database, email_service, enquiries, orders
from app.config import settings
from app.main import app
from app.security import create_access_token, hash_password


@pytest.fixture
def api_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    sent_codes: list[tuple[str, str]] = []
    monkeypatch.setattr(database, "SQLITE_DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(settings, "database_url", "")
    monkeypatch.setattr(settings, "jwt_secret", "isolated-functional-test-secret-32-bytes")
    monkeypatch.setattr(
        auth,
        "send_otp_email",
        lambda email, code, purpose="verification": sent_codes.append((email, code)),
    )
    monkeypatch.setattr(
        orders,
        "send_order_receipt_email",
        lambda order, payment_received=False: False,
    )
    monkeypatch.setattr(orders, "send_order_receipt_whatsapp", lambda order: False)
    monkeypatch.setattr(enquiries, "send_enquiry_notification", lambda enquiry: False)

    with TestClient(app) as client:
        yield client, sent_codes


def test_signup_and_password_reset_work_with_sqlite(api_client):
    client, sent_codes = api_client
    email = "customer@example.com"

    sent = client.post("/api/auth/send-otp", json={"email": email})
    assert sent.status_code == 200
    verified = client.post(
        "/api/auth/verify-otp",
        json={"email": email, "code": sent_codes[-1][1]},
    )
    assert verified.status_code == 200

    signup = client.post(
        "/api/auth/signup",
        json={
            "name": "Test Customer",
            "email": email,
            "phone": "0000000000",
            "password": "OriginalPass123",
            "confirm_password": "OriginalPass123",
        },
    )
    assert signup.status_code == 201

    reset_sent = client.post("/api/auth/password-reset/send-otp", json={"email": email})
    assert reset_sent.status_code == 200
    reset = client.post(
        "/api/auth/password-reset",
        json={
            "email": email,
            "code": sent_codes[-1][1],
            "new_password": "UpdatedPass123",
            "confirm_password": "UpdatedPass123",
        },
    )
    assert reset.status_code == 200
    assert client.post(
        "/api/auth/login",
        json={"email": email, "password": "OriginalPass123"},
    ).status_code == 401
    assert client.post(
        "/api/auth/login",
        json={"email": email, "password": "UpdatedPass123"},
    ).status_code == 200


def test_registration_reports_existing_email(api_client):
    client, sent_codes = api_client
    email = "registered@example.com"
    assert client.post("/api/auth/send-otp", json={"email": email}).status_code == 200
    assert client.post(
        "/api/auth/verify-otp",
        json={"email": email, "code": sent_codes[-1][1]},
    ).status_code == 200
    assert client.post(
        "/api/auth/signup",
        json={
            "name": "Registered Customer",
            "email": email,
            "phone": "0000000000",
            "password": "RegisteredPass123",
            "confirm_password": "RegisteredPass123",
        },
    ).status_code == 201

    duplicate_otp = client.post("/api/auth/send-otp", json={"email": email})
    duplicate_signup = client.post(
        "/api/auth/signup",
        json={
            "name": "Registered Customer",
            "email": email,
            "phone": "0000000000",
            "password": "RegisteredPass123",
            "confirm_password": "RegisteredPass123",
        },
    )

    expected_detail = "This email is already registered. Please log in instead."
    assert duplicate_otp.status_code == 409
    assert duplicate_otp.json()["detail"] == expected_detail
    assert duplicate_signup.status_code == 409
    assert duplicate_signup.json()["detail"] == expected_detail


def test_send_otp_reports_smtp_recipient_rejection(api_client, monkeypatch):
    client, _ = api_client

    class RefusingSMTP:
        def __init__(self, host, port, timeout):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def send_message(self, message):
            return {
                message["To"]: (550, b"Recipient address rejected"),
            }

    monkeypatch.setattr(email_service.settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(email_service.settings, "smtp_from_email", "noreply@mohera.in")
    monkeypatch.setattr(email_service.settings, "smtp_username", "")
    monkeypatch.setattr(email_service.settings, "smtp_use_tls", False)
    monkeypatch.setattr(email_service.smtplib, "SMTP", RefusingSMTP)
    monkeypatch.setattr(auth, "send_otp_email", email_service.send_otp_email)

    response = client.post("/api/auth/send-otp", json={"email": "customer@example.com"})

    assert response.status_code == 503
    assert response.json()["detail"] == "Could not send the verification email."


def test_authenticated_cart_checkout_profile_and_address_book(api_client):
    client, sent_codes = api_client
    email = "profile-customer@example.com"

    sent = client.post("/api/auth/send-otp", json={"email": email})
    assert sent.status_code == 200
    verified = client.post(
        "/api/auth/verify-otp",
        json={"email": email, "code": sent_codes[-1][1]},
    )
    assert verified.status_code == 200
    signup = client.post(
        "/api/auth/signup",
        json={
            "name": "Profile Customer",
            "email": email,
            "phone": "0000000000",
            "password": "ProfilePass123",
            "confirm_password": "ProfilePass123",
        },
    )
    assert signup.status_code == 201

    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": "ProfilePass123"},
    )
    assert login.status_code == 200
    client.headers.update({"Authorization": f"Bearer {login.json()['access_token']}"})
    current_user = client.get("/api/auth/me")
    assert current_user.status_code == 200
    assert current_user.json()["email"] == email

    address_data = {
        "label": "Home",
        "full_name": "Profile Customer",
        "phone": "0000000000",
        "address_line1": "1 Test Street",
        "city": "Test City",
        "state": "Test State",
        "pincode": "000001",
    }
    first_address = client.post("/api/addresses", json=address_data)
    assert first_address.status_code == 201
    assert first_address.json()["is_default"] is True
    second_address = client.post(
        "/api/addresses",
        json={**address_data, "label": "Office", "address_line1": "2 Test Street"},
    )
    assert second_address.status_code == 201
    address_id = second_address.json()["id"]

    updated_address = client.patch(
        f"/api/addresses/{address_id}",
        json={"city": "Updated City"},
    )
    assert updated_address.status_code == 200
    assert updated_address.json()["city"] == "Updated City"
    default_address = client.patch(f"/api/addresses/{address_id}/default")
    assert default_address.status_code == 200
    assert default_address.json()["is_default"] is True
    assert client.get("/api/addresses").json()[0]["id"] == address_id

    products = client.get("/api/products?status=active")
    combo = next(product for product in products.json() if product["category"] == "combo")
    perfumes = {product["product_name"]: product for product in products.json()}
    added_cart = client.post(
        "/api/cart",
        json={"product_id": combo["id"], "quantity": 1},
    )
    assert added_cart.status_code == 201
    duplicate_cart = client.post(
        "/api/cart",
        json={"product_id": combo["id"], "quantity": 2},
    )
    assert duplicate_cart.status_code == 201
    assert duplicate_cart.json()["items"][0]["quantity"] == 3
    cart_item_id = added_cart.json()["items"][0]["id"]
    updated_cart = client.patch(
        f"/api/cart/{cart_item_id}",
        json={"quantity": 2},
    )
    assert updated_cart.status_code == 200
    assert updated_cart.json()["total"] == 1500
    combo_product_ids = [
        perfumes["Mohera Belle"]["id"],
        perfumes["Devinoire Aphira"]["id"],
    ]
    built_combo_cart = client.post(
        "/api/cart/combo",
        json={"product_ids": combo_product_ids},
    )
    assert built_combo_cart.status_code == 201
    assert built_combo_cart.json()["count"] == 4
    assert client.get("/api/cart/count").json()["count"] == 4

    unchecked_order = client.post(
        "/api/orders/checkout",
        json={"address_id": address_id, "terms_accepted": False},
    )
    assert unchecked_order.status_code == 422

    order = client.post(
        "/api/orders/checkout",
        json={
            "address_id": address_id,
            "payment_mode": "WhatsApp Payment",
            "terms_accepted": True,
            "combos": [{"product_ids": combo_product_ids}],
        },
    )
    assert order.status_code == 201
    order_id = order.json()["id"]
    assert order.json()["total_price"] == 3696.55
    assert order.json()["delivery_method"] == "standard"
    assert order.json()["delivery_charge"] == 60
    assert client.get("/api/cart").json()["count"] == 0

    history = client.get("/api/orders/my-orders")
    assert history.status_code == 200
    assert history.json()[0]["id"] == order_id
    detail = client.get(f"/api/orders/my-orders/{order_id}")
    assert detail.status_code == 200
    assert len(detail.json()["items"]) == 3
    discounted_lines = [
        item for item in detail.json()["items"]
        if "Build Your Combo - 5% off" in item["product_name"]
    ]
    assert sorted(item["unit_price"] for item in discounted_lines) == [940.5, 1196.05]

    review = client.post(
        f"/api/orders/{order_id}/reviews",
        json={
            "product_id": combo["id"],
            "product_name": combo["product_name"],
            "rating": 5,
            "review_title": "Test",
            "comment": "A test review.",
        },
    )
    assert review.status_code == 201
    assert len(client.get("/api/orders/reviews/my").json()) == 1

    deleted_address = client.delete(f"/api/addresses/{first_address.json()['id']}")
    assert deleted_address.status_code == 204
    assert client.get("/api/addresses").json()[0]["id"] == address_id
    noida_address = client.patch(
        f"/api/addresses/{address_id}",
        json={"city": "Noida"},
    )
    assert noida_address.status_code == 200
    assert client.post(
        "/api/cart",
        json={"product_id": perfumes["Mohera Belle"]["id"], "quantity": 1},
    ).status_code == 201
    same_day_order = client.post(
        "/api/orders/checkout",
        json={
            "address_id": address_id,
            "delivery_method": "same_day",
            "terms_accepted": True,
        },
    )
    assert same_day_order.status_code == 201
    assert same_day_order.json()["delivery_method"] == "same_day"
    assert same_day_order.json()["delivery_charge"] == 100
    assert same_day_order.json()["total_price"] == 1090


def test_guest_checkout_validates_combo_items_and_applies_discount(api_client):
    client, _ = api_client
    products = client.get("/api/products?status=active").json()
    perfume_ids = [
        next(product["id"] for product in products if product["product_name"] == name)
        for name in ("Mohera Belle", "Devinoire Aphira")
    ]
    checkout_details = {
        "customer_name": "Combo Guest",
        "phone": "0000000000",
        "email": "",
        "address_line1": "1 Test Street",
        "city": "Test City",
        "state": "Test State",
        "pincode": "000001",
        "terms_accepted": True,
        "items": [{"product_id": product_id, "quantity": 1} for product_id in perfume_ids],
        "combos": [{"product_ids": perfume_ids}],
    }

    unchecked_order = client.post(
        "/api/orders/guest-checkout",
        json={**checkout_details, "terms_accepted": False},
    )
    assert unchecked_order.status_code == 422

    order = client.post("/api/orders/guest-checkout", json=checkout_details)

    assert order.status_code == 201
    assert order.json()["total_price"] == 2196.55
    assert order.json()["delivery_method"] == "standard"
    assert order.json()["delivery_charge"] == 60
    assert len(order.json()["items"]) == 2
    assert all(
        "Build Your Combo - 5% off" in item["product_name"]
        for item in order.json()["items"]
    )

    repeated_perfume_combo = client.post(
        "/api/orders/guest-checkout",
        json={
            **checkout_details,
            "items": [{"product_id": perfume_ids[0], "quantity": 2}],
            "combos": [{"product_ids": [perfume_ids[0], perfume_ids[0]]}],
        },
    )
    assert repeated_perfume_combo.status_code == 201
    assert repeated_perfume_combo.json()["total_price"] == 1941

    same_day_order = client.post(
        "/api/orders/guest-checkout",
        json={
            **checkout_details,
            "city": "Gurugram",
            "delivery_method": "same_day",
        },
    )
    assert same_day_order.status_code == 201
    assert same_day_order.json()["total_price"] == 2236.55
    assert same_day_order.json()["delivery_method"] == "same_day"
    assert same_day_order.json()["delivery_charge"] == 100

    unavailable_same_day = client.post(
        "/api/orders/guest-checkout",
        json={
            **checkout_details,
            "delivery_method": "same_day",
        },
    )
    assert unavailable_same_day.status_code == 400
    assert unavailable_same_day.json()["detail"] == (
        "Same-day delivery is available only in Delhi, Noida, Ghaziabad, and Gurgaon."
    )

    invalid_combo = client.post(
        "/api/orders/guest-checkout",
        json={
            **checkout_details,
            "combos": [{"product_ids": [perfume_ids[0], perfume_ids[0]]}],
        },
    )
    assert invalid_combo.status_code == 400
    assert invalid_combo.json()["detail"] == (
        "Each selected combo perfume must be present in your cart."
    )


def test_enquiry_route_is_registered_and_health_check_has_no_email_side_effect(api_client):
    client, _ = api_client
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "database": "connected"}

    enquiry = client.post(
        "/api/enquiries",
        json={
            "name": "Test Customer",
            "email": "customer@example.com",
            "phone": "0000000000",
            "enquiry": "Isolated enquiry test",
        },
    )
    assert enquiry.status_code == 201
    assert enquiry.json()["email_sent"] is False
    assert enquiry.json()["status"] == "new"


def test_guest_checkout_uses_database_product_price_and_name(api_client):
    client, _ = api_client
    products = client.get("/api/products?status=active")
    assert products.status_code == 200
    combo = next(product for product in products.json() if product["category"] == "combo")

    response = client.post(
        "/api/orders/guest-checkout",
        json={
            "customer_name": "Guest Customer",
            "phone": "0000000000",
            "email": "",
            "address_line1": "1 Test Street",
            "city": "Test City",
            "state": "Test State",
            "pincode": "000001",
            "payment_mode": "WhatsApp Payment",
            "terms_accepted": True,
            "items": [
                {
                    "product_id": combo["id"],
                    "quantity": 2,
                    "product_name": "Forged Product Name",
                    "unit_price": 1,
                    "total_price": 2,
                }
            ],
        },
    )

    assert response.status_code == 201
    order = response.json()
    assert order["total_price"] == 1560
    assert order["payment_mode"] == "WhatsApp Payment"
    assert order["items"][0]["unit_price"] == 750
    assert order["items"][0]["product_name"] == combo["product_name"]


def test_devinoire_products_have_updated_selling_prices(api_client):
    client, _ = api_client

    response = client.get("/api/products")

    assert response.status_code == 200
    devinoire_products = [
        product
        for product in response.json()
        if product["product_name"].lower().startswith("devinoire ")
    ]
    assert len(devinoire_products) == 8
    assert all(
        product["price"] == 1259 and product["selling_price"] == 1259
        for product in devinoire_products
    )


def test_admin_can_report_and_update_enquiries(api_client):
    client, _ = api_client
    login = client.post(
        "/api/admin/login",
        json={"username": "admin", "password": "Yash#1008"},
    )
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    enquiry = client.post(
        "/api/enquiries",
        json={
            "name": "Admin Report Customer",
            "email": "report-customer@example.com",
            "phone": "0000000000",
            "enquiry": "Check enquiry reporting.",
        },
    )
    assert enquiry.status_code == 201

    report = client.get("/api/admin/enquiries/report", headers=headers)
    assert report.status_code == 200
    reported_enquiry = next(
        item for item in report.json() if item["id"] == enquiry.json()["id"]
    )
    assert reported_enquiry["updated_at"] is not None

    updated = client.patch(
        f"/api/admin/enquiries/{enquiry.json()['id']}/status",
        headers=headers,
        json={"status": "resolved"},
    )
    assert updated.status_code == 200
    assert updated.json()["status"] == "resolved"


def test_admin_orders_are_visible_only_to_admin(api_client):
    client, _ = api_client
    with database.get_connection() as connection:
        connection.execute(
            "INSERT INTO admins (username, password_hash, role) VALUES (%s, %s, %s)",
            ("customer-admin", hash_password("CustomerPass123"), "user"),
        )

    non_admin_login = client.post(
        "/api/admin/login",
        json={"username": "customer-admin", "password": "CustomerPass123"},
    )
    assert non_admin_login.status_code == 401

    login = client.post(
        "/api/admin/login",
        json={"username": "admin", "password": "Yash#1008"},
    )
    assert login.status_code == 200
    admin_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    created = client.post(
        "/api/orders",
        json={
            "customer_name": "Admin Orders Customer",
            "phone": "0000000000",
            "address": "1 Test Street",
            "total_price": 50,
            "payment_mode": "Cash on Delivery",
            "send_email": False,
            "send_whatsapp": False,
            "items": [
                {
                    "product_name": "Admin Orders Test Product",
                    "quantity": 1,
                    "unit_price": 50,
                    "total_price": 50,
                }
            ],
        },
    )
    assert created.status_code == 201

    visible_orders = client.get("/api/orders", headers=admin_headers)
    assert visible_orders.status_code == 200
    assert any(order["id"] == created.json()["id"] for order in visible_orders.json())

    user_token = create_access_token(user_id=1, email="customer@example.com")
    denied = client.get(
        "/api/orders",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert denied.status_code == 401


def test_enquiry_notification_is_sent_to_the_mohera_inbox(monkeypatch):
    from app import email_service

    sent_messages = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def starttls(self, context):
            pass

        def send_message(self, message):
            sent_messages.append(message)
            return {}

    monkeypatch.setattr(email_service.settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(email_service.settings, "smtp_from_email", "noreply@mohera.in")
    monkeypatch.setattr(email_service.settings, "smtp_username", "")
    monkeypatch.setattr(email_service.settings, "smtp_use_tls", True)
    monkeypatch.setattr(email_service.smtplib, "SMTP", FakeSMTP)

    assert email_service.send_enquiry_notification(
        {
            "name": "Test Customer",
            "email": "customer@example.com",
            "phone": "0000000000",
            "enquiry": "Please share product details.",
        }
    )
    assert len(sent_messages) == 1
    assert sent_messages[0]["To"] == "info@mohera.in"
    assert sent_messages[0]["Reply-To"] == "customer@example.com"
    assert "Please share product details." in sent_messages[0].get_content()


def test_enquiry_submission_reports_email_delivery_status(api_client, monkeypatch):
    client, _ = api_client
    notified = []
    monkeypatch.setattr(
        enquiries,
        "send_enquiry_notification",
        lambda details: notified.append(details) or True,
    )

    response = client.post(
        "/api/enquiries",
        json={
            "name": "Test Customer",
            "email": "customer@example.com",
            "phone": "0000000000",
            "enquiry": "Please share product details.",
        },
    )

    assert response.status_code == 201
    assert response.json()["email_sent"] is True
    assert notified == [
        {
            "name": "Test Customer",
            "email": "customer@example.com",
            "phone": "0000000000",
            "enquiry": "Please share product details.",
        }
    ]


def test_order_email_uses_order_confirmation_and_eau_de_parfum_wording(monkeypatch):
    from app import email_service

    sent_messages = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def send_message(self, message):
            sent_messages.append(message)

    monkeypatch.setattr(email_service.settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(email_service.settings, "smtp_from_email", "noreply@mohera.in")
    monkeypatch.setattr(email_service.settings, "smtp_username", "")
    monkeypatch.setattr(email_service.settings, "smtp_use_tls", False)
    monkeypatch.setattr(email_service.smtplib, "SMTP", FakeSMTP)

    assert email_service.send_order_receipt_email(
        {
            "id": 42,
            "customer_name": "Test Customer",
            "email": "customer@example.com",
            "phone": "0000000000",
            "address": "1 Test Street",
            "total_price": 1259,
            "payment_mode": "Cash on Delivery",
            "payment_status": "pending",
            "items": [],
        }
    )

    assert len(sent_messages) == 1
    message = sent_messages[0]
    assert message["Subject"] == (
        "Order Confirmation #MOH-ORD-42 | MOHERA Eau de Parfum"
    )
    plain_text = message.get_body("plain").get_content()
    html_content = message.get_body("html").get_content()
    assert "Order Confirmation" in plain_text
    assert "MOHERA Eau de Parfum" in plain_text
    assert "This is a computer-generated receipt. No signature is required." in plain_text
    assert "This is a computer-generated receipt. No signature is required." in html_content
    assert "Tax Invoice" not in html_content
    assert "Haute Parfumerie" not in html_content
    assert "Authorized Signatory" not in html_content

    assert email_service.send_order_receipt_email(
        {
            "id": 42,
            "customer_name": "Test Customer",
            "email": "customer@example.com",
            "phone": "0000000000",
            "address": "1 Test Street",
            "total_price": 1259,
            "payment_mode": "Cash",
            "payment_status": "success",
            "items": [],
        },
        payment_received=True,
    )
    payment_message = sent_messages[1]
    assert payment_message["Subject"] == (
        "Payment Received #MOH-ORD-42 | MOHERA Eau de Parfum"
    )
    assert "We have received and recorded your payment" in (
        payment_message.get_body("plain").get_content()
    )
    assert "Payment Received" in payment_message.get_body("html").get_content()


def test_create_order_returns_each_line_item_once(api_client):
    client, _ = api_client

    response = client.post(
        "/api/orders",
        json={
            "customer_name": "Order API Customer",
            "phone": "0000000000",
            "address": "1 Test Street",
            "total_price": 50,
            "payment_mode": "Cash on Delivery",
            "send_email": False,
            "send_whatsapp": False,
            "items": [
                {
                    "product_name": "Smoke Test Product",
                    "quantity": 1,
                    "unit_price": 50,
                    "total_price": 50,
                }
            ],
        },
    )

    assert response.status_code == 201
    assert len(response.json()["items"]) == 1


def test_admin_payment_confirmation_sends_email_once(api_client, monkeypatch):
    client, _ = api_client
    login = client.post(
        "/api/admin/login",
        json={"username": "admin", "password": "Yash#1008"},
    )
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    created = client.post(
        "/api/orders",
        json={
            "customer_name": "Payment Test Customer",
            "phone": "0000000000",
            "email": "customer@example.com",
            "address": "1 Test Street",
            "total_price": 50,
            "payment_mode": "Cash",
            "send_email": False,
            "send_whatsapp": False,
            "items": [
                {
                    "product_name": "Payment Test Product",
                    "quantity": 1,
                    "unit_price": 50,
                    "total_price": 50,
                }
            ],
        },
    )
    assert created.status_code == 201

    email_attempts = []
    monkeypatch.setattr(
        orders,
        "send_order_receipt_email",
        lambda order, payment_received=False: email_attempts.append(
            (order, payment_received)
        ) or True,
    )
    payload = {"payment_status": "success", "paid_status": 1}
    first_confirmation = client.patch(
        f"/api/orders/{created.json()['id']}/status",
        json=payload,
        headers=headers,
    )
    repeated_confirmation = client.patch(
        f"/api/orders/{created.json()['id']}/status",
        json=payload,
        headers=headers,
    )

    assert first_confirmation.status_code == 200
    assert first_confirmation.json()["paid_status"] == 1
    assert first_confirmation.json()["payment_status"] == "success"
    assert first_confirmation.json()["email_sent"] is True
    assert repeated_confirmation.status_code == 200
    assert repeated_confirmation.json()["email_sent"] is False
    assert len(email_attempts) == 1
    assert email_attempts[0][1] is True
