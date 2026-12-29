"""Emails people who are invited to a wishlist.

The invitation is there when they sign in, whether or not the email arrives.
"""
import html
from typing import Literal

from fastapi import HTTPException

from app.core.config import settings
from app.core.constants import WorkspaceRole
from app.core.rate_limit import (
    invitation_email_limiter,
    invitation_email_repeat_limiter,
    invitation_email_site_limiter,
)
from app.integrations import mailer
from app.models import User, Workspace, WorkspaceInvitation
from app.services.invitation_service import INVITATION_DAYS

# "skipped": email is off, or a limit was reached
EmailStatus = Literal["sent", "failed", "skipped"]


def _one_line(value: str | None, limit: int) -> str:
    """User-written text made safe for a subject line."""
    text = " ".join("".join(c if c.isprintable() else " " for c in value or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _allowed(inviter: User, email: str) -> bool:
    try:
        # Inviting and cancelling can't be used to flood someone
        invitation_email_repeat_limiter.check(f"{inviter.id}:{email}")
        invitation_email_limiter.check(str(inviter.id))
        invitation_email_site_limiter.check("site")
    except HTTPException:
        return False
    return True


def build(workspace: Workspace, inviter: User, invitation: WorkspaceInvitation) -> mailer.Email:
    who = _one_line(inviter.name, 60) or "Someone"
    title = _one_line(workspace.name, 80)
    # The dashboard shows waiting invitations, and it's where sign-in leads
    link = f"{settings.FRONTEND_URL.rstrip('/')}/dashboard"
    can = "add and edit wishes" if invitation.role == WorkspaceRole.EDITOR else "see the wishes"
    offer = f"Accept to join the wishlist. You'll be able to {can} on it."
    how = f"Sign in with Google as {invitation.email} to answer. The invite lasts {INVITATION_DAYS} days."
    ignore = "Don't know them, or not interested? Ignore this email and nothing happens."

    text = f"{who} invited you to \"{title}\" on Wisho.\n\n{offer}\n\nSee the invite: {link}\n\n{how}\n\n{ignore}\n"
    # Names are written by users: always escaped
    body = f"""\
<!doctype html>
<html lang="en">
<body style="margin:0;padding:24px;background:#f4f5f0;font-family:Arial,Helvetica,sans-serif;color:#0b0d0c">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:480px;background:#ffffff;border-radius:20px;overflow:hidden">
<tr><td style="background:#d5ff35;padding:20px 28px;font-size:22px;font-weight:bold">wisho.</td></tr>
<tr><td style="padding:28px">
<h1 style="margin:0 0 12px;font-size:22px;line-height:1.3;word-break:break-word">{html.escape(who)} invited you to &ldquo;{html.escape(title)}&rdquo;</h1>
<p style="margin:0 0 24px;font-size:16px;line-height:1.5">{offer}</p>
<a href="{html.escape(link)}" style="display:inline-block;background:#0b0d0c;color:#d5ff35;padding:14px 24px;border-radius:999px;font-size:16px;font-weight:bold;text-decoration:none">See the invite</a>
<p style="margin:28px 0 0;font-size:13px;line-height:1.5;color:#5b625e">{html.escape(how)}</p>
<p style="margin:8px 0 0;font-size:13px;line-height:1.5;color:#5b625e">{ignore}</p>
</td></tr></table>
</td></tr></table>
</body>
</html>
"""
    return mailer.Email(
        to=invitation.email,
        subject=f"{who} invited you to \"{title}\" on Wisho",
        text=text,
        html=body
    )


def send_invitations(
    workspace: Workspace,
    inviter: User,
    invitations: list[WorkspaceInvitation]
) -> list[EmailStatus]:
    """One result per invitation, in order."""
    results: list[EmailStatus] = ["skipped"] * len(invitations)
    if not mailer.is_configured():
        return results

    chosen = [i for i, invitation in enumerate(invitations) if _allowed(inviter, invitation.email)]
    if chosen:
        sent = mailer.send([build(workspace, inviter, invitations[i]) for i in chosen])
        for i, ok in zip(chosen, sent):
            results[i] = "sent" if ok else "failed"
            if not ok:
                # Let the owner try again today
                invitation_email_repeat_limiter.undo(f"{inviter.id}:{invitations[i].email}")
    return results
