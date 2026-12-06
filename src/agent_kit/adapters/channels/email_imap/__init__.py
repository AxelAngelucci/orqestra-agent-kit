"""IMAP/SMTP email channel adapter."""

from agent_kit.adapters.channels.email_imap.gateway import EmailIMAPGateway, EmailPoller

__all__ = ["EmailIMAPGateway", "EmailPoller"]
