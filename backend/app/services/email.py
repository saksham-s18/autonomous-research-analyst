import asyncio
import smtplib
from email.message import EmailMessage

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class EmailService:
    """Delivers transactional emails (e.g., account verification)."""

    def __init__(self) -> None:
        self.settings = get_settings()

    @property
    def provider(self) -> str:
        """Return the effective delivery mode: 'smtp' or 'console'."""
        if self.settings.email_provider.lower() == "smtp" and bool(self.settings.smtp_host):
            return "smtp"
        return "console"

    def build_verification_url(self, token: str) -> str:
        """Construct the web verification URL containing the token."""
        base = self.settings.frontend_base_url.rstrip("/")
        return f"{base}/verify-email?token={token}"

    def build_verification_html(
        self,
        verification_url: str,
        salutation: str,
    ) -> str:
        """Construct a responsive HTML email template for verification."""
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Verify your email</title>
</head>
<body style="margin: 0; padding: 0; background-color: #090d11; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; color: #f0f3f6;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background-color: #090d11; padding: 40px 20px;">
    <tr>
      <td align="center">
        <table width="100%" max-width="540" cellpadding="0" cellspacing="0" style="max-width: 540px; background-color: #11161d; border: 1px solid #1e2631; border-radius: 12px; padding: 36px 32px; box-shadow: 0 10px 25px rgba(0, 0, 0, 0.5);">
          <tr>
            <td style="text-align: center; padding-bottom: 24px;">
              <h1 style="margin: 0; font-size: 22px; font-weight: 600; color: #f0f3f6; letter-spacing: -0.02em;">Autonomous Research Analyst</h1>
              <p style="margin: 4px 0 0; font-size: 13px; color: #94a3b8;">Evidence-based intelligence workspace</p>
            </td>
          </tr>
          <tr>
            <td style="font-size: 15px; line-height: 1.6; color: #cbd5e1; padding-bottom: 28px;">
              <p style="margin: 0 0 16px;">{salutation}</p>
              <p style="margin: 0 0 16px;">Thank you for creating an account with Autonomous Research Analyst.</p>
              <p style="margin: 0;">Please click the button below to verify your email address and activate your isolated research workspace:</p>
            </td>
          </tr>
          <tr>
            <td align="center" style="padding-bottom: 28px;">
              <a href="{verification_url}" style="display: inline-block; background-color: #10b981; color: #051b11; font-weight: 600; font-size: 14px; text-decoration: none; padding: 12px 28px; border-radius: 8px; box-shadow: 0 2px 8px rgba(16, 185, 129, 0.35);">Verify Email Address</a>
            </td>
          </tr>
          <tr>
            <td style="font-size: 12px; line-height: 1.6; color: #64748b; border-top: 1px solid #1e2631; padding-top: 20px;">
              <p style="margin: 0 0 8px;">If the button above does not work, copy and paste this link into your browser:</p>
              <p style="margin: 0 0 16px; word-break: break-all; color: #10b981;">{verification_url}</p>
              <p style="margin: 0;">This link will expire in {self.settings.verification_token_expire_hours} hours. If you did not create this account, you can safely disregard this email.</p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""

    async def send_verification_email(
        self,
        to_email: str,
        token: str,
        name: str | None = None,
    ) -> bool:
        """Send verification email via configured provider (console or SMTP)."""
        if self.provider == "console" and self.settings.is_production:
            logger.error(
                "email_console_delivery_blocked",
                extra={
                    "to_email": to_email,
                    "reason": "console_provider_in_production",
                },
            )
            return False

        verification_url = self.build_verification_url(token)
        salutation = f"Hi {name}," if name else "Hello,"

        subject = "Verify your email — Autonomous Research Analyst"
        body_text = f"""{salutation}

Thank you for registering for the Autonomous Research Analyst.

Please click the link below to verify your email address and activate your research workspace:
{verification_url}

This link will expire in {self.settings.verification_token_expire_hours} hours.
If you did not create this account, you can safely ignore this email.
"""
        body_html = self.build_verification_html(verification_url, salutation)

        # In development / console mode, output clearly to terminal logs
        if self.provider == "console":
            logger.info(
                "email_verification_sent_console",
                extra={"to_email": to_email},
            )
            print("\n==================================================================")
            print("[EMAIL SERVICE — DEVELOPMENT CONSOLE MODE]")
            print(f"To: {to_email}")
            print(f"Subject: {subject}")
            print(f"Verification URL: {verification_url}")
            print(f"Expires In: {self.settings.verification_token_expire_hours} hours")
            print("==================================================================\n")
            return True

        # SMTP mode for production delivery (run non-blocking via asyncio.to_thread)
        try:
            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = self.settings.smtp_from_email
            msg["To"] = to_email
            msg.set_content(body_text)
            msg.add_alternative(body_html, subtype="html")

            def _send_smtp_sync() -> bool:
                host = self.settings.smtp_host
                port = self.settings.smtp_port
                timeout = self.settings.smtp_timeout
                use_ssl = self.settings.smtp_use_ssl or port == 465

                if use_ssl:
                    server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=timeout)
                else:
                    server = smtplib.SMTP(host, port, timeout=timeout)

                with server:
                    if not use_ssl and self.settings.smtp_use_tls:
                        server.starttls()
                    if self.settings.smtp_username and self.settings.smtp_password:
                        server.login(self.settings.smtp_username, self.settings.smtp_password)
                    server.send_message(msg)
                return True

            await asyncio.to_thread(_send_smtp_sync)
            logger.info("email_verification_sent_smtp", extra={"to_email": to_email})
            return True
        except (OSError, smtplib.SMTPException) as e:
            logger.error("email_delivery_failed", extra={"to_email": to_email, "error": str(e)})
            return False
