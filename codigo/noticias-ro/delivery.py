"""Preparación del resumen y entrega a Telegram o al buzón local."""

import html
import json
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from dotenv import dotenv_values

from filters import canonical_url


class DeliveryRejected(Exception):
    """Telegram ha rechazado el envío de forma explícita."""


class DeliveryUnknown(Exception):
    """No se puede saber si Telegram recibió el mensaje."""


class NoRedirects(HTTPRedirectHandler):
    """Evita reenviar las credenciales a otra dirección."""

    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def short_text(value, limit):
    text = str(value or '')
    if len(text) > limit:
        text = text[:limit] + '…'
    return html.escape(text)


def format_digest(articles, heading='Resumen personalizado'):
    """Devuelve el mensaje y sólo las noticias que caben dentro de él."""
    parts = ['<b>' + short_text(heading, 120) + '</b>']
    selected_articles = []
    for article in articles:
        url = article.get('url') or ''
        safe_url = ''
        try:
            canonical_url(url)
            if len(url) <= 500:
                safe_url = html.escape(url, quote=True)
        except ValueError:
            pass
        title = short_text(article.get('title') or 'Sin título', 95)
        if safe_url:
            title = f'<a href="{safe_url}">{title}</a>'
        item = (
            f'{len(selected_articles) + 1}. <b>{title}</b>\n'
            f'{short_text(article.get("summary"), 120)}\n'
            f'Fuente: {short_text(article.get("source"), 50)} · Puntos: {article.get("score", 0)}\n'
            f'Motivo: {short_text(", ".join(article.get("reasons", [])), 90)}'
        )
        candidate_message = '\n\n'.join(parts + [item])
        # Los caracteres fuera del plano básico ocupan dos unidades UTF-16.
        if len(candidate_message.encode('utf-16-le')) // 2 > 3700:
            break
        parts.append(item)
        selected_articles.append(article)
    if not selected_articles:
        parts.append('No hay noticias que cumplan tus preferencias en este período.')
    return '\n\n'.join(parts), selected_articles


def validate_credentials(token, chat_id):
    if not isinstance(token, str) or not re.fullmatch(r'\d+:[A-Za-z0-9_-]{20,}', token):
        raise ValueError('Falta un TOKEN válido en config/.env.')
    if isinstance(chat_id, bool) or not re.fullmatch(r'[1-9]\d*', str(chat_id)):
        raise ValueError('TELEGRAM_CHAT_ID debe ser el ID positivo de un chat privado.')
    return token, int(chat_id)


def read_credentials(path):
    """Las variables del entorno tienen prioridad sobre el archivo local."""
    values = dotenv_values(path)
    token = os.environ.get('TOKEN', values.get('TOKEN'))
    chat_id = os.environ.get('TELEGRAM_CHAT_ID', values.get('TELEGRAM_CHAT_ID'))
    return validate_credentials(token, chat_id)


def send_telegram(token, chat_id, message):
    """Hace un solo intento. Un resultado desconocido no se reenvía aquí."""
    token, chat_id = validate_credentials(token, chat_id)
    body = json.dumps({
        'chat_id': chat_id, 'text': message, 'parse_mode': 'HTML',
        'link_preview_options': {'is_disabled': True},
    }).encode('utf-8')
    request = Request(
        f'https://api.telegram.org/bot{token}/sendMessage',
        data=body, headers={'Content-Type': 'application/json'}, method='POST',
    )
    opener = build_opener(NoRedirects())
    try:
        try:
            response = opener.open(request, timeout=25)
        except HTTPError as error:
            # HTTPError también permite leer el cuerpo de la respuesta.
            response = error
        with response:
            status = response.code
            payload = json.loads(response.read(65537))
    except (URLError, OSError, TimeoutError, HTTPException, ValueError):
        # Las excepciones originales pueden contener la URL con el token.
        raise DeliveryUnknown('No se pudo confirmar la respuesta de Telegram.') from None
    if isinstance(payload, dict):
        result = payload.get('result')
        if (status == 200 and payload.get('ok') is True and isinstance(result, dict)
                and type(result.get('message_id')) is int and result['message_id'] > 0):
            return {
                'transport': 'telegram', 'message_id': result['message_id'],
                'sent_at': datetime.now(timezone.utc).isoformat(),
            }
        if 200 <= status < 500 and payload.get('ok') is False:
            raise DeliveryRejected('Telegram rechazó el envío.')
    raise DeliveryUnknown('La respuesta no confirma el envío.')


def send_local(directory, message):
    """Guarda una copia HTML sin enviar nada a servicios externos."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    filename = now.strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8] + '.html'
    page = (
        '<!doctype html><html lang="es"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>Noticias RO · Resumen recibido</title><style>'
        'body{max-width:760px;margin:40px auto;padding:0 24px;font:16px/1.6 Arial}'
        'a{color:#174a78}</style><h1>Resumen recibido</h1>'
        '<p>Buzón local. Este archivo no constituye un envío a Telegram.</p>'
        f'<p>{now.isoformat()}</p><article>{message.replace(chr(10), "<br>")}</article></html>'
    )
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory, delete=False) as output:
            temporary_path = Path(output.name)
            output.write(page)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary_path, directory / filename)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    return {'transport': 'local', 'file': filename, 'sent_at': now.isoformat()}
