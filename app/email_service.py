import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import Any

from app.config import settings

logger = logging.getLogger(__name__)


def send_otp_email(recipient: str, code: str, purpose: str = "verification") -> None:
    if not settings.smtp_host or not settings.smtp_from_email:
        raise RuntimeError("SMTP_HOST and SMTP_FROM_EMAIL must be configured.")

    subject = "Your MOHERA password reset code" if purpose == "password reset" else "Your MOHERA verification code"
    code_label = "password reset code" if purpose == "password reset" else "verification code"
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings.smtp_from_email
    message["To"] = recipient
    message.set_content(
        f"Your MOHERA {code_label} is {code}. "
        f"It expires in {settings.otp_expiration_minutes} minutes."
    )

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as server:
        if settings.smtp_use_tls:
            server.starttls(context=ssl.create_default_context())
        if settings.smtp_username:
            server.login(settings.smtp_username, settings.smtp_password)
        refused_recipients = server.send_message(message)
        if refused_recipients:
            raise smtplib.SMTPRecipientsRefused(refused_recipients)


def send_enquiry_notification(enquiry: dict[str, str]) -> bool:
    recipient = "info@mohera.in"
    if not settings.smtp_host or not settings.smtp_from_email:
        logger.warning(
            "SMTP host or from email not configured. Cannot send enquiry notification."
        )
        return False

    message = EmailMessage()
    message["Subject"] = "New Website Enquiry | MOHERA"
    message["From"] = settings.smtp_from_email
    message["To"] = recipient
    message["Reply-To"] = enquiry["email"]
    message.set_content(
        "A new enquiry was submitted on the MOHERA website.\n\n"
        f"Name: {enquiry['name']}\n"
        f"Email: {enquiry['email']}\n"
        f"Phone: {enquiry['phone']}\n\n"
        "Enquiry:\n"
        f"{enquiry['enquiry']}\n"
    )

    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as server:
            if settings.smtp_use_tls:
                server.starttls(context=ssl.create_default_context())
            if settings.smtp_username:
                server.login(settings.smtp_username, settings.smtp_password)
            refused_recipients = server.send_message(message)
        if refused_recipients:
            logger.warning(
                "SMTP server refused the enquiry notification for %s", recipient
            )
            return False
        logger.info("Enquiry notification email sent to %s", recipient)
        return True
    except (OSError, smtplib.SMTPException) as exc:
        logger.warning(
            "Failed to send enquiry notification email to %s: %s", recipient, exc
        )
        return False


def send_order_receipt_email(
    order: dict[str, Any],
    payment_received: bool = False,
) -> bool:
    """Send an order confirmation or payment-received email to the customer."""
    recipient = (order.get("email") or "").strip()
    if not recipient or "@" not in recipient or recipient.endswith("@mohera.com"):
        return False

    if not settings.smtp_host or not settings.smtp_from_email:
        logger.warning("SMTP host or from email not configured. Cannot send order receipt email.")
        return False

    order_id = order.get("id", "N/A")
    customer_name = order.get("customer_name", "Valued Patron")
    total_price = f"{float(order.get('total_price', 0)):,.2f}"
    payment_mode = order.get("payment_mode", "Cash")
    payment_status = str(order.get("payment_status", "success")).capitalize()
    email_title = "Payment Received" if payment_received else "Order Confirmation"
    status_label = "Payment Received" if payment_received else payment_status
    confirmation_message = (
        "We have received and recorded your payment for this order."
        if payment_received
        else f"Your Order #MOH-ORD-{order_id} has been recorded."
    )
    gst_no = getattr(settings, "gst_number", "20BAFPM0160B1ZO")
    delivery_charge = float(order.get("delivery_charge", 0) or 0)
    delivery_method = order.get("delivery_method", "standard")
    delivery_label = "Same-day delivery" if delivery_method == "same_day" else "Standard delivery"
    delivery_row_html = (
        f"""
        <tr>
            <td style="padding: 4px 0; color: #666;">{delivery_label}:</td>
            <td style="padding: 4px 0; color: #1a1a1a; text-align: right;">₹{delivery_charge:,.2f}</td>
        </tr>
        """
        if delivery_charge > 0
        else ""
    )
    order_date = order.get("order_datetime")
    if hasattr(order_date, "strftime"):
        date_str = order_date.strftime("%d %B %Y, %I:%M %p")
    else:
        date_str = str(order_date or "Today")

    items = order.get("items", [])
    items_rows_html = ""
    for idx, itm in enumerate(items, start=1):
        p_name = itm.get("product_name") if isinstance(itm, dict) else getattr(itm, "product_name", "")
        qty = itm.get("quantity") if isinstance(itm, dict) else getattr(itm, "quantity", 1)
        unit = itm.get("unit_price") if isinstance(itm, dict) else getattr(itm, "unit_price", 0)
        tot = itm.get("total_price") if isinstance(itm, dict) else getattr(itm, "total_price", 0)
        items_rows_html += f"""
        <tr>
            <td style="padding: 10px 12px; border-bottom: 1px solid #e8dfd3; color: #333;">{idx}</td>
            <td style="padding: 10px 12px; border-bottom: 1px solid #e8dfd3; color: #1a1a1a; font-weight: 600;">{p_name}</td>
            <td style="padding: 10px 12px; border-bottom: 1px solid #e8dfd3; color: #555; text-align: center;">{qty}</td>
            <td style="padding: 10px 12px; border-bottom: 1px solid #e8dfd3; color: #555; text-align: right;">₹{float(unit):,.2f}</td>
            <td style="padding: 10px 12px; border-bottom: 1px solid #e8dfd3; color: #b48c20; font-weight: 600; text-align: right;">₹{float(tot):,.2f}</td>
        </tr>
        """

    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <title>MOHERA {email_title} #{order_id}</title>
    </head>
    <body style="margin: 0; padding: 20px; background-color: #f7f5f0; font-family: 'Helvetica Neue', Arial, sans-serif;">
        <table width="100%" cellpadding="0" cellspacing="0" style="max-width: 680px; margin: 0 auto; background: #ffffff; border: 1px solid #d4af37; border-radius: 12px; overflow: hidden; box-shadow: 0 4px 20px rgba(0,0,0,0.06);">
            <!-- Header -->
            <tr>
                <td style="background: linear-gradient(135deg, #111111, #24211a); padding: 32px 30px; text-align: center; border-bottom: 3px solid #b48c20;">
                    <h1 style="margin: 0; color: #d4af37; font-size: 24px; letter-spacing: 0.25em; text-transform: uppercase;">MOHERA</h1>
                    <p style="margin: 6px 0 0; color: #e5d5be; font-size: 11px; letter-spacing: 0.15em; text-transform: uppercase;">Eau de Parfum • Artisanal Scents</p>
                    <p style="margin: 8px 0 0; color: #b48c20; font-size: 11px;">GSTIN: {gst_no}</p>
                </td>
            </tr>

            <!-- Body -->
            <tr>
                <td style="padding: 30px;">
                    <table width="100%" cellpadding="0" cellspacing="0" style="margin-bottom: 24px;">
                        <tr>
                            <td valign="top">
                                <h2 style="margin: 0 0 8px; color: #1a1a1a; font-size: 18px; font-weight: 600;">{email_title}</h2>
                                <p style="margin: 0; color: #666; font-size: 13px;">Order No: <strong style="color: #1a1a1a;">#MOH-ORD-{order_id}</strong></p>
                                <p style="margin: 4px 0 0; color: #666; font-size: 13px;">Date: {date_str}</p>
                            </td>
                            <td valign="top" style="text-align: right;">
                                <span style="display: inline-block; padding: 4px 12px; background: #ecfdf5; color: #065f46; border: 1px solid #a7f3d0; border-radius: 20px; font-size: 12px; font-weight: 600; text-transform: uppercase;">
                                    {status_label}
                                </span>
                                <p style="margin: 6px 0 0; color: #777; font-size: 12px;">Paid via: {payment_mode}</p>
                            </td>
                        </tr>
                    </table>

                    <p style="margin: 0 0 20px; color: #333; font-size: 14px;">{confirmation_message}</p>

                    <!-- Customer Info Box -->
                    <div style="background: #faf8f5; border: 1px solid #e8dfd3; border-radius: 8px; padding: 16px; margin-bottom: 24px;">
                        <h4 style="margin: 0 0 6px; color: #b48c20; font-size: 12px; letter-spacing: 0.1em; text-transform: uppercase;">Billed To:</h4>
                        <p style="margin: 0; color: #1a1a1a; font-size: 14px; font-weight: 600;">{customer_name}</p>
                        <p style="margin: 3px 0 0; color: #555; font-size: 13px;">Phone: {order.get('phone', '—')} | Email: {recipient}</p>
                        <p style="margin: 3px 0 0; color: #555; font-size: 13px;">Delivery: {order.get('address', '—')}</p>
                    </div>

                    <!-- Items Table -->
                    <table width="100%" cellpadding="0" cellspacing="0" style="border-collapse: collapse; margin-bottom: 20px; font-size: 13px;">
                        <thead>
                            <tr style="background: #faf8f5;">
                                <th style="padding: 10px 12px; text-align: left; border-bottom: 2px solid #b48c20; color: #555; font-size: 11px; text-transform: uppercase;">#</th>
                                <th style="padding: 10px 12px; text-align: left; border-bottom: 2px solid #b48c20; color: #555; font-size: 11px; text-transform: uppercase;">Fragrance Description</th>
                                <th style="padding: 10px 12px; text-align: center; border-bottom: 2px solid #b48c20; color: #555; font-size: 11px; text-transform: uppercase;">Qty</th>
                                <th style="padding: 10px 12px; text-align: right; border-bottom: 2px solid #b48c20; color: #555; font-size: 11px; text-transform: uppercase;">Rate</th>
                                <th style="padding: 10px 12px; text-align: right; border-bottom: 2px solid #b48c20; color: #555; font-size: 11px; text-transform: uppercase;">Amount</th>
                            </tr>
                        </thead>
                        <tbody>
                            {items_rows_html}
                        </tbody>
                    </table>

                    <!-- Total Section -->
                    <table width="100%" cellpadding="0" cellspacing="0" style="margin-top: 10px;">
                        <tr>
                            <td width="55%"></td>
                            <td width="45%">
                                <table width="100%" cellpadding="0" cellspacing="0" style="font-size: 13px;">
                                    <tr>
                                        <td style="padding: 4px 0; color: #666;">Taxes (GST Included):</td>
                                        <td style="padding: 4px 0; color: #1a1a1a; text-align: right;">18% Included</td>
                                    </tr>
                                    {delivery_row_html}
                                    <tr>
                                        <td style="padding: 8px 0; border-top: 2px solid #b48c20; font-size: 16px; font-weight: 700; color: #1a1a1a;">Grand Total:</td>
                                        <td style="padding: 8px 0; border-top: 2px solid #b48c20; font-size: 18px; font-weight: 700; color: #b48c20; text-align: right;">₹{total_price}</td>
                                    </tr>
                                </table>
                            </td>
                        </tr>
                    </table>

                    <!-- Note -->
                    <div style="margin-top: 30px; padding: 14px 18px; background: #fffcf5; border-left: 3px solid #b48c20; border-radius: 4px; font-size: 12px; color: #666;">
                        Thank you for your patronage. Every MOHERA bottle is bottled and packed with precision. Keep stored away from direct sunlight for supreme longevity.
                        <br><strong>This is a computer-generated receipt. No signature is required.</strong>
                    </div>
                </td>
            </tr>

            <!-- Footer -->
            <tr>
                <td style="background: #faf8f5; padding: 18px 30px; text-align: center; border-top: 1px solid #e8dfd3; color: #888; font-size: 11px;">
                    MOHERA Eau de Parfum • www.mohera.in • Inquiries: narayanyash10@gmail.com
                </td>
            </tr>
        </table>
    </body>
    </html>
    """

    message = EmailMessage()
    message["Subject"] = f"{email_title} #MOH-ORD-{order_id} | MOHERA Eau de Parfum"
    message["From"] = settings.smtp_from_email
    message["To"] = recipient
    message.set_content(
        f"Dear {customer_name},\n\n"
        f"{email_title} #MOH-ORD-{order_id}\n\n"
        "Thank you for choosing MOHERA Eau de Parfum.\n"
        f"{confirmation_message}\n"
        f"Grand Total: INR {total_price} ({payment_mode} - {payment_status})\n\n"
        "This is a computer-generated receipt. No signature is required."
    )
    message.add_alternative(html_content, subtype="html")

    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as server:
            if settings.smtp_use_tls:
                server.starttls(context=ssl.create_default_context())
            if settings.smtp_username:
                server.login(settings.smtp_username, settings.smtp_password)
            server.send_message(message)
        logger.info("Order receipt email sent to %s for Order #%s", recipient, order_id)
        return True
    except Exception as exc:
        logger.warning("Failed to send order receipt email to %s: %s", recipient, exc)
        return False
