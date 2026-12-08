"""Envio de e-mails transacionais (redefinicao de senha, convites)."""

import logging
import smtplib
from email.message import EmailMessage

from app.config import get_settings


logger = logging.getLogger(__name__)

# Nos testes, as mensagens ficam aqui em vez de serem enviadas.
outbox: list[EmailMessage] | None = None


def is_configured() -> bool:
    return bool(get_settings().smtp_host)


def send_email(to: str, subject: str, body: str) -> bool:
    settings = get_settings()
    message = EmailMessage()
    message["From"] = settings.smtp_from
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)

    if outbox is not None:
        outbox.append(message)
        return True

    if not settings.smtp_host:
        # Sem SMTP: em desenvolvimento o conteudo vai para o log; em
        # producao, so o aviso (o conteudo pode ter links com token).
        if settings.is_production:
            logger.warning("SMTP nao configurado: e-mail '%s' nao enviado.", subject)
        else:
            logger.info("E-mail (SMTP nao configurado) para %s: %s\n%s", to, subject, body)
        return False

    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
            if settings.smtp_starttls:
                smtp.starttls()
            if settings.smtp_username and settings.smtp_password:
                smtp.login(settings.smtp_username, settings.smtp_password.get_secret_value())
            smtp.send_message(message)
        return True
    except (OSError, smtplib.SMTPException):
        logger.exception("Falha ao enviar e-mail '%s'.", subject)
        return False
