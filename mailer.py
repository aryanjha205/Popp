"""Modular SMTP mailer, notification logger, and WhatsApp helper for Popp."""

from __future__ import annotations

import logging
import os
import re
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from jinja2 import Environment, FileSystemLoader, select_autoescape

from database import DBConnection, utc_now_iso

logger = logging.getLogger("popp.mailer")

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "emails")


def normalize_whatsapp_phone(phone: str | None) -> str:
    """Normalize phone number into digits-only format suitable for wa.me links."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 10:
        digits = f"91{digits}"
    return digits


def build_whatsapp_link(phone: str | None, message: str) -> str:
    """Generate a pre-formatted https://wa.me/<phone>?text=<encoded_message> deep-link."""
    digits = normalize_whatsapp_phone(phone)
    encoded = quote(message, safe="")
    if digits:
        return f"https://wa.me/{digits}?text={encoded}"
    return f"https://wa.me/?text={encoded}"


def dispatch_whatsapp_webhook(phone: str, message: str, event_type: str) -> bool:
    """Optional webhook / WhatsApp Cloud API hook for automated server-side alerts."""
    webhook_url = os.getenv("WHATSAPP_WEBHOOK_URL", "").strip()
    api_token = os.getenv("WHATSAPP_API_TOKEN", "").strip()
    phone_number_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()

    if not webhook_url and not (api_token and phone_number_id):
        return False

    try:
        import json

        if webhook_url:
            payload = json.dumps({"phone": normalize_whatsapp_phone(phone), "message": message, "event_type": event_type}).encode("utf-8")
            req = Request(webhook_url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
            with urlopen(req, timeout=5):
                return True

        url = f"https://graph.facebook.com/v20.0/{phone_number_id}/messages"
        payload = json.dumps({
            "messaging_product": "whatsapp",
            "to": normalize_whatsapp_phone(phone),
            "type": "text",
            "text": {"body": message},
        }).encode("utf-8")
        req = Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_token}"},
            method="POST",
        )
        with urlopen(req, timeout=5):
            return True
    except Exception as exc:
        logger.warning("WhatsApp webhook dispatch failed (%s): %s", event_type, exc)
        return False


def build_booking_whatsapp_links(
    booking: dict[str, Any],
    client: dict[str, Any] | None = None,
    decorator: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Generate role-appropriate WhatsApp quick-send links for a booking."""
    client_name = (client or {}).get("name") or booking.get("client_name") or "there"
    client_phone = booking.get("contact_phone") or (client or {}).get("phone") or booking.get("client_phone") or ""
    dec_name = (decorator or {}).get("name") or booking.get("decorator_name") or "Popp Decorator"
    dec_phone = (decorator or {}).get("phone") or booking.get("decorator_phone") or ""
    dec_rating = (decorator or {}).get("avg_rating") or booking.get("decorator_avg_rating") or 5.0

    package_title = booking.get("package_title") or "Celebration Setup"
    category = booking.get("category") or "Event"
    event_date = booking.get("event_date") or ""
    time_slot = booking.get("time_slot") or ""
    total_inr = float(booking.get("total_price_inr") or 0)
    payout_inr = float(booking.get("decorator_payout_inr") or 0)
    status = booking.get("status") or "Pending"
    display_status = {
        "Assigned": "Decorator Assigned",
        "In Progress": "Setup In Progress",
    }.get(status, status)

    client_self_msg = (
        f"Popp Booking #POPP-{booking['id']} Summary:\n"
        f"Package: {package_title} ({category})\n"
        f"Schedule: {event_date} | {time_slot}\n"
        f"Address: {booking.get('address')}, {booking.get('city')}\n"
        f"Total (incl. GST): Rs.{total_inr:,.2f}\n"
        f"Status: {display_status}"
    )
    admin_to_client_msg = (
        f"Hi {client_name}! Your Popp decorator {dec_name} (★{float(dec_rating):.1f}) "
        f"is assigned for {event_date} ({time_slot}) for your {package_title} setup!"
    )
    admin_to_decorator_msg = (
        f"Hi {dec_name}, new Popp task #POPP-{booking['id']} ({package_title}) "
        f"is dispatched for {event_date} {time_slot} at {booking.get('address')}, {booking.get('city')}. "
        f"Guaranteed payout: Rs.{payout_inr:,.2f}."
    )
    decorator_to_client_msg = (
        f"Hi {client_name}, your Popp decorator {dec_name} is {display_status} "
        f"for your {category} setup ({package_title})!"
    )
    admin_payout_msg = (
        f"Hi {dec_name}, your Popp payout of Rs.{payout_inr:,.2f} for Booking #POPP-{booking['id']} "
        f"has been paid! Ref: {booking.get('payout_ref') or 'N/A'}. Thank you!"
    )

    return {
        "client_share": build_whatsapp_link(client_phone, client_self_msg),
        "admin_notify_client": build_whatsapp_link(client_phone, admin_to_client_msg),
        "admin_notify_decorator": build_whatsapp_link(dec_phone, admin_to_decorator_msg),
        "decorator_status_update": build_whatsapp_link(client_phone, decorator_to_client_msg),
        "admin_payout_confirmation": build_whatsapp_link(dec_phone, admin_payout_msg),
    }


class MailerService:
    """Nodemailer-compatible SMTP transport with Jinja2 templates and DB logging."""

    def __init__(self) -> None:
        self.env = Environment(
            loader=FileSystemLoader(TEMPLATE_DIR),
            autoescape=select_autoescape(["html", "xml"]),
        )

    def _smtp_config(self) -> dict[str, Any]:
        return {
            "mode": os.getenv("SMTP_MODE", "smtp").strip().lower(),
            "host": os.getenv("SMTP_HOST", "").strip(),
            "port": int(os.getenv("SMTP_PORT", "587") or 587),
            "secure": os.getenv("SMTP_SECURE", "tls").strip().lower(),
            "user": os.getenv("SMTP_USER", "").strip(),
            "pass": os.getenv("SMTP_PASS", "").strip(),
            "from_name": os.getenv("SMTP_FROM_NAME", "Popp Celebrations").strip(),
            "from_email": os.getenv("SMTP_FROM_EMAIL", "").strip() or os.getenv("SMTP_USER", "").strip() or "no-reply@popp.in",
            "app_base_url": os.getenv("APP_BASE_URL", "http://localhost:5000").strip().rstrip("/"),
        }

    def render_template(self, template_name: str, context: dict[str, Any]) -> str:
        template = self.env.get_template(template_name)
        return template.render(**context)

    def send_and_log(
        self,
        db: DBConnection,
        *,
        booking_id: int | None,
        recipient_email: str,
        recipient_role: str,
        email_type: str,
        subject: str,
        template_name: str,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        cfg = self._smtp_config()
        full_ctx = {**context, "subject": subject, "app_base_url": cfg["app_base_url"]}
        html_body = self.render_template(template_name, full_ctx)

        delivery_status = "logged"
        can_send = (
            cfg["mode"] != "log"
            and bool(cfg["host"])
            and bool(cfg["user"])
            and bool(cfg["pass"])
            and bool(recipient_email)
        )

        if can_send:
            try:
                msg = MIMEMultipart("alternative")
                msg["Subject"] = subject
                msg["From"] = f"{cfg['from_name']} <{cfg['from_email']}>"
                msg["To"] = recipient_email
                msg.attach(MIMEText(html_body, "html", "utf-8"))

                if cfg["secure"] == "ssl" or cfg["port"] == 465:
                    with smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=8) as server:
                        server.login(cfg["user"], cfg["pass"])
                        server.sendmail(cfg["from_email"], [recipient_email], msg.as_string())
                else:
                    with smtplib.SMTP(cfg["host"], cfg["port"], timeout=8) as server:
                        server.ehlo()
                        server.starttls()
                        server.ehlo()
                        server.login(cfg["user"], cfg["pass"])
                        server.sendmail(cfg["from_email"], [recipient_email], msg.as_string())
                delivery_status = "sent"
                logger.info("SMTP email sent [%s] -> %s (%s)", email_type, recipient_email, subject)
            except Exception as exc:
                delivery_status = "logged_fallback"
                logger.warning("SMTP failed (%s). Falling back to log mode for %s: %s", exc, recipient_email, subject)
        else:
            logger.info("[LOCAL EMAIL LOG] To: %s | Type: %s | Subject: %s", recipient_email, email_type, subject)

        sent_at = utc_now_iso()
        log_id = db.insert_returning_id(
            """
            INSERT INTO notification_logs (
                booking_id, recipient_email, recipient_role, email_type, subject, html_preview, delivery_status, sent_at
            ) VALUES (
                :booking_id, :recipient_email, :recipient_role, :email_type, :subject, :html_preview, :delivery_status, :sent_at
            )
            """,
            {
                "booking_id": booking_id,
                "recipient_email": recipient_email,
                "recipient_role": recipient_role,
                "email_type": email_type,
                "subject": subject,
                "html_preview": html_body,
                "delivery_status": delivery_status,
                "sent_at": sent_at,
            },
        )
        return {
            "id": log_id,
            "booking_id": booking_id,
            "recipient_email": recipient_email,
            "recipient_role": recipient_role,
            "email_type": email_type,
            "subject": subject,
            "delivery_status": delivery_status,
            "sent_at": sent_at,
        }

    def send_booking_confirmation(self, db: DBConnection, booking: dict[str, Any], client: dict[str, Any]) -> dict[str, Any]:
        recipient = booking.get("contact_email") or client["email"]
        return self.send_and_log(
            db,
            booking_id=booking["id"],
            recipient_email=recipient,
            recipient_role="client",
            email_type="booking_confirmation",
            subject=f"Popp Booking Confirmed! #POPP-{booking['id']} ({booking['package_title']})",
            template_name="booking_confirmation.html",
            context={"booking": booking, "client": client},
        )

    def send_decorator_assigned(
        self,
        db: DBConnection,
        booking: dict[str, Any],
        client: dict[str, Any],
        decorator: dict[str, Any],
    ) -> dict[str, Any]:
        recipient = booking.get("contact_email") or client["email"]
        return self.send_and_log(
            db,
            booking_id=booking["id"],
            recipient_email=recipient,
            recipient_role="client",
            email_type="decorator_assigned",
            subject=f"Your Popp Decorator {decorator['name']} (★{decorator['avg_rating']:.1f}) is Assigned!",
            template_name="decorator_assigned.html",
            context={"booking": booking, "client": client, "decorator": decorator},
        )

    def send_task_dispatched(
        self,
        db: DBConnection,
        booking: dict[str, Any],
        client: dict[str, Any],
        decorator: dict[str, Any],
    ) -> dict[str, Any]:
        return self.send_and_log(
            db,
            booking_id=booking["id"],
            recipient_email=decorator["email"],
            recipient_role="decorator",
            email_type="task_dispatched",
            subject=f"New Popp Task Dispatched #POPP-{booking['id']} | Payout ₹{booking['decorator_payout_inr']:.0f}",
            template_name="task_dispatched.html",
            context={"booking": booking, "client": client, "decorator": decorator},
        )

    def send_status_update(
        self,
        db: DBConnection,
        booking: dict[str, Any],
        client: dict[str, Any],
        decorator: dict[str, Any],
    ) -> dict[str, Any]:
        status = booking["status"]
        status_copy = {
            "En Route": (
                "Decorator En Route! 🚗",
                "En Route",
                f"Your Popp decorator {decorator['name']} is on the way to your venue with your celebration kit.",
            ),
            "In Progress": (
                "Setup In Progress! ✨",
                "Setup In Progress",
                f"Your Popp decorator {decorator['name']} has arrived and started transforming your space.",
            ),
            "Completed": (
                "Celebration Setup Complete! 🎉",
                "Completed",
                f"Your {booking['package_title']} setup is ready! Thank you for celebrating with Popp.",
            ),
        }
        headline, display_status, message = status_copy.get(
            status,
            (f"Booking Update: {status}", status, f"Your booking status is now {status}."),
        )
        recipient = booking.get("contact_email") or client["email"]
        return self.send_and_log(
            db,
            booking_id=booking["id"],
            recipient_email=recipient,
            recipient_role="client",
            email_type=f"status_{status.lower().replace(' ', '_')}",
            subject=f"Popp #POPP-{booking['id']}: {display_status}",
            template_name="status_update.html",
            context={
                "booking": booking,
                "client": client,
                "decorator": decorator,
                "headline": headline,
                "display_status": display_status,
                "message": message,
            },
        )

    def send_payout_receipt(
        self,
        db: DBConnection,
        booking: dict[str, Any],
        decorator: dict[str, Any],
    ) -> dict[str, Any]:
        return self.send_and_log(
            db,
            booking_id=booking["id"],
            recipient_email=decorator["email"],
            recipient_role="decorator",
            email_type="payout_receipt",
            subject=f"Popp Payout Receipt #POPP-{booking['id']} | ₹{booking['decorator_payout_inr']:.2f} Paid",
            template_name="payout_receipt.html",
            context={"booking": booking, "decorator": decorator},
        )
