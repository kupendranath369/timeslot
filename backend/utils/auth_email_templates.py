"""
Clock-In — Stage 5D.2 Transactional Authentication Email Templates.

Provides clean, mobile-friendly HTML (light Aqua Crystal palette) and plain-text
templates for:
  A. Employee account verification (initial OTP)
  B. Resend verification code (replacement OTP)
  C. Password reset (15-minute single-use link)
  D. Successful password change notification

All dynamic fields are HTML-escaped; never logs or embeds secrets outside the
rendered email body.
"""
from __future__ import annotations

import html
from typing import Tuple


def _wrap_html(title: str, preheader: str, content_html: str) -> str:
    safe_title = html.escape(title)
    safe_pre = html.escape(preheader)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title}</title>
</head>
<body style="margin:0;padding:0;background-color:#F0F9FF;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#0F172A;">
  <div style="display:none;max-height:0;overflow:hidden;opacity:0;">{safe_pre}</div>
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#F0F9FF;padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:520px;background-color:#FFFFFF;border-radius:16px;border:1px solid #BAE6FD;overflow:hidden;">
          <tr>
            <td style="background:linear-gradient(135deg,#E0F7FA 0%,#BAE6FD 100%);padding:22px 28px;border-bottom:1px solid #BAE6FD;">
              <div style="font-size:20px;font-weight:700;letter-spacing:-0.3px;color:#0369A1;">Clock-In</div>
              <div style="font-size:12px;color:#0C4A6E;margin-top:2px;">Institutional HRMS &amp; Attendance</div>
            </td>
          </tr>
          <tr>
            <td style="padding:28px;font-size:15px;line-height:1.6;color:#1E293B;">
              {content_html}
            </td>
          </tr>
          <tr>
            <td style="background-color:#F8FAFC;padding:16px 28px;border-top:1px solid #E2E8F0;font-size:12px;line-height:1.5;color:#64748B;">
              This is an automated security message from Clock-In. Do not share verification codes or reset links with anyone, including HR or IT staff.
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def render_verification_email(
    *,
    employee_name: str,
    org_name: str,
    employee_code: str,
    otp_code: str,
    expiry_minutes: int = 10,
) -> Tuple[str, str, str]:
    """Template A: Initial employee account verification OTP."""
    subject = "Clock-In — Verify Your Institutional Account"
    name = (employee_name or "Employee").strip()
    org = (org_name or "your organisation").strip()
    safe_name = html.escape(name)
    safe_org = html.escape(org)
    safe_emp = html.escape(employee_code)
    safe_otp = html.escape(otp_code)

    text_body = (
        f"Hello {name},\n\n"
        f"Use the following single-use verification code to activate your Clock-In account for {org} "
        f"(Employee ID: {employee_code}):\n\n"
        f"    {otp_code}\n\n"
        f"This code expires in {expiry_minutes} minutes and can only be used once.\n\n"
        f"If you did not request this verification, please ignore this email or contact your HR administrator.\n"
    )
    body_html = _wrap_html(
        subject,
        f"Your Clock-In verification code expires in {expiry_minutes} minutes.",
        f"""<p style="margin:0 0 14px 0;">Hello <strong>{safe_name}</strong>,</p>
        <p style="margin:0 0 16px 0;">Enter the single-use verification code below to verify your institutional email and activate your Clock-In account for <strong>{safe_org}</strong> (Employee ID: <code>{safe_emp}</code>).</p>
        <div style="margin:20px 0;padding:18px;background-color:#ECFEFF;border:1px solid #67E8F9;border-radius:12px;text-align:center;">
          <div style="font-size:11px;text-transform:uppercase;letter-spacing:1px;color:#0E7490;margin-bottom:6px;">Verification Code</div>
          <div style="font-size:32px;font-weight:700;letter-spacing:8px;color:#0369A1;font-family:Consolas,Menlo,monospace;">{safe_otp}</div>
        </div>
        <p style="margin:0 0 12px 0;font-size:13px;color:#475569;">This code is valid for <strong>{expiry_minutes} minutes</strong> and becomes invalid after 5 incorrect attempts or once used.</p>
        <p style="margin:0;font-size:13px;color:#475569;">If you did not request this, please contact your HR administrator.</p>""",
    )
    return subject, text_body, body_html


def render_resend_verification_email(
    *,
    employee_name: str,
    org_name: str,
    employee_code: str,
    otp_code: str,
    expiry_minutes: int = 10,
) -> Tuple[str, str, str]:
    """Template B: Replacement verification OTP after resend."""
    subject = "Clock-In — New Account Verification Code"
    name = (employee_name or "Employee").strip()
    org = (org_name or "your organisation").strip()
    safe_name = html.escape(name)
    safe_org = html.escape(org)
    safe_emp = html.escape(employee_code)
    safe_otp = html.escape(otp_code)

    text_body = (
        f"Hello {name},\n\n"
        f"A new single-use Clock-In verification code has been issued for {org} (Employee ID: {employee_code}). "
        f"Any previous verification codes are now invalid.\n\n"
        f"    {otp_code}\n\n"
        f"This code expires in {expiry_minutes} minutes.\n\n"
        f"If you did not request a new code, please contact your HR administrator.\n"
    )
    body_html = _wrap_html(
        subject,
        f"Your new Clock-In verification code expires in {expiry_minutes} minutes.",
        f"""<p style="margin:0 0 14px 0;">Hello <strong>{safe_name}</strong>,</p>
        <p style="margin:0 0 16px 0;">A new single-use verification code has been generated for <strong>{safe_org}</strong> (Employee ID: <code>{safe_emp}</code>). All earlier verification codes have been invalidated.</p>
        <div style="margin:20px 0;padding:18px;background-color:#ECFEFF;border:1px solid #67E8F9;border-radius:12px;text-align:center;">
          <div style="font-size:11px;text-transform:uppercase;letter-spacing:1px;color:#0E7490;margin-bottom:6px;">New Verification Code</div>
          <div style="font-size:32px;font-weight:700;letter-spacing:8px;color:#0369A1;font-family:Consolas,Menlo,monospace;">{safe_otp}</div>
        </div>
        <p style="margin:0;font-size:13px;color:#475569;">Valid for <strong>{expiry_minutes} minutes</strong>. If you did not request this, contact your HR administrator.</p>""",
    )
    return subject, text_body, body_html


def render_password_reset_email(
    *,
    employee_name: str,
    org_name: str,
    reset_link: str,
    expiry_minutes: int = 15,
    initiated_by_hr: bool = False,
) -> Tuple[str, str, str]:
    """Template C: Single-use password reset link."""
    subject = "Clock-In — Password Reset Link"
    name = (employee_name or "Employee").strip()
    org = (org_name or "your organisation").strip()
    safe_name = html.escape(name)
    safe_org = html.escape(org)
    safe_link = html.escape(reset_link, quote=True)
    lead = (
        f"Your HR administrator at {org} initiated a password reset for your Clock-In account."
        if initiated_by_hr
        else f"We received a request to reset the password for your Clock-In account at {org}."
    )
    safe_lead = html.escape(lead)

    text_body = (
        f"Hello {name},\n\n"
        f"{lead}\n\n"
        f"Use this single-use link within {expiry_minutes} minutes to choose a new password:\n"
        f"{reset_link}\n\n"
        f"If you did not request this reset, you can safely ignore this email or inform your HR administrator.\n"
    )
    body_html = _wrap_html(
        subject,
        f"Reset your Clock-In password within {expiry_minutes} minutes.",
        f"""<p style="margin:0 0 14px 0;">Hello <strong>{safe_name}</strong>,</p>
        <p style="margin:0 0 18px 0;">{safe_lead}</p>
        <div style="margin:22px 0;text-align:center;">
          <a href="{safe_link}" style="display:inline-block;padding:12px 24px;background-color:#0284C7;color:#FFFFFF;text-decoration:none;font-weight:600;border-radius:10px;font-size:14px;">Reset Password</a>
        </div>
        <p style="margin:0 0 10px 0;font-size:13px;color:#475569;">This single-use link expires in <strong>{expiry_minutes} minutes</strong> and invalidates any earlier reset links.</p>
        <p style="margin:0;font-size:12px;color:#64748B;word-break:break-all;">If the button does not work, copy and paste this link:<br />{safe_link}</p>""",
    )
    return subject, text_body, body_html


def render_password_changed_email(
    *,
    employee_name: str,
    org_name: str,
    changed_at_ist: str,
) -> Tuple[str, str, str]:
    """Template D: Security confirmation after password reset/change."""
    subject = "Clock-In — Your Password Was Changed"
    name = (employee_name or "Employee").strip()
    org = (org_name or "your organisation").strip()
    safe_name = html.escape(name)
    safe_org = html.escape(org)
    safe_time = html.escape(changed_at_ist)

    text_body = (
        f"Hello {name},\n\n"
        f"The password for your Clock-In account at {org} was successfully updated on {changed_at_ist}.\n"
        f"All previous active sessions have been signed out for your security.\n\n"
        f"If you did not make this change, contact your HR administrator immediately.\n"
    )
    body_html = _wrap_html(
        subject,
        "Your Clock-In password was successfully updated.",
        f"""<p style="margin:0 0 14px 0;">Hello <strong>{safe_name}</strong>,</p>
        <p style="margin:0 0 14px 0;">Your Clock-In password for <strong>{safe_org}</strong> was successfully updated on <strong>{safe_time}</strong>.</p>
        <div style="margin:16px 0;padding:14px 16px;background-color:#F0FDF4;border:1px solid #BBF7D0;border-radius:10px;font-size:13px;color:#166534;">
          All previous active sessions have been signed out automatically.
        </div>
        <p style="margin:0;font-size:13px;color:#475569;">If you did not perform this change, please contact your HR administrator immediately.</p>""",
    )
    return subject, text_body, body_html
