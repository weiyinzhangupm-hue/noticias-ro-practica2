"""Inicio del robot: recoger noticias, comprobar el horario y guardar resultados."""
import argparse
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import storage
from delivery import (DeliveryRejected, format_digest, read_credentials,
                      send_local, send_telegram)
from feeds import CATALOG, fetch_news
from filters import parse_keywords, score_article
from runtime import acquire_lock, write_json
from statistics_report import export_report

ROOT = Path(__file__).resolve().parent
UTC = timezone.utc


def load_settings(path):
    """Valida los datos al inicio para evitar errores durante el envío."""
    settings = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    defaults = {'sources': list(CATALOG), 'interests': '', 'excluded': '',
                'digest_time': '20:00', 'timezone': 'Europe/Paris',
                'poll_seconds': 300, 'check_seconds': 10, 'max_items': 10,
                'transport': 'local'}
    if not isinstance(settings, dict) or set(settings) - set(defaults):
        raise ValueError('La configuración contiene campos desconocidos.')
    settings = {**defaults, **settings}
    sources = settings['sources']
    if (not isinstance(sources, list) or not sources
            or any(not isinstance(source, str) or source not in CATALOG for source in sources)
            or len(sources) != len(set(sources))):
        raise ValueError('Selecciona fuentes válidas sin repetirlas.')
    settings['keywords'] = parse_keywords(settings['interests'])
    settings['excluded_words'] = parse_keywords(settings['excluded'])
    hour = settings['digest_time']
    if not isinstance(hour, str) or (hour != 'off' and not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', hour)):
        raise ValueError('La hora debe tener formato HH:MM; off activa el envío inmediato.')
    ZoneInfo(settings['timezone'])
    for name, minimum, maximum in [('poll_seconds', 30, 86400), ('check_seconds', 1, 60), ('max_items', 1, 10)]:
        value = settings[name]
        if type(value) is not int or not minimum <= value <= maximum:
            raise ValueError(f'{name}: valor fuera de rango.')
    if settings['transport'] not in ('local', 'telegram'):
        raise ValueError('El transporte debe ser local o telegram.')
    return settings


def collect_news(connection, settings):
    """El fallo de una fuente no impide leer las demás."""
    results = []
    for source_id in settings['sources']:
        try:
            articles = fetch_news(source_id)
            new_count = 0
            for article in articles:
                decision = score_article(article['title'], article['summary'],
                                         settings['keywords'], settings['excluded_words'])
                inserted = storage.save_article(connection, article, source_id, decision, datetime.now(UTC))
                new_count += int(inserted)
            results.append({'source': source_id, 'status': 'ok', 'received': len(articles), 'new': new_count})
        except (OSError, ValueError, RuntimeError) as error:
            results.append({'source': source_id, 'status': 'error', 'error': type(error).__name__})
    return results


def deliver_due(connection, settings, directory, token=None, chat_id=None, now=None):
    """Comprueba la fecha, reserva una tanda y registra el resultado del transporte."""
    now = now or datetime.now(UTC)
    last_failure = storage.last_failure(connection)
    if last_failure and (now - datetime.fromisoformat(last_failure)).total_seconds() < 300:
        return None
    storage.refresh_pending(connection, settings['keywords'], settings['excluded_words'])
    local_time = now.astimezone(ZoneInfo(settings['timezone']))
    daily = settings['digest_time'] != 'off'
    if daily and local_time.strftime('%H:%M') < settings['digest_time']:
        return None
    period = 'daily:' + local_time.date().isoformat() if daily else None
    previous = storage.get_delivery(connection, period) if period else None
    if previous and previous['status'] != 'failed':
        return None
    articles = storage.candidates(connection, now, settings['sources'], settings['max_items'])
    heading = f'Resumen diario · {local_time:%d/%m/%Y}' if daily else 'Noticias para ti'
    message, digest_articles = format_digest(articles, heading)
    if not digest_articles:
        return None
    article_ids = [article['article_id'] for article in digest_articles]
    if period is None:
        identity = ','.join(str(article_id) for article_id in article_ids)
        period = 'instant:' + hashlib.sha256(identity.encode()).hexdigest()
    delivery_id = storage.claim_delivery(connection, period, article_ids, now)
    if delivery_id is None:
        return None
    receipt = None
    try:
        if settings['transport'] == 'telegram':
            receipt = send_telegram(token, chat_id, message)
        else:
            receipt = send_local(Path(directory) / 'inbox', message)
        if not receipt:
            raise RuntimeError('Falta confirmación del envío.')
    except DeliveryRejected:
        status = 'failed'
    except Exception:
        status = 'unknown'
    except BaseException:
        storage.finish_delivery(connection, delivery_id, 'unknown', datetime.now(UTC), 'interrupted')
        raise
    else:
        status = 'sent'
    finished_at = max(now, datetime.now(UTC))
    storage.finish_delivery(connection, delivery_id, status, finished_at,
                            '' if status == 'sent' else 'transport_' + status)
    return {'status': status, 'count': len(article_ids), 'period': period, 'receipt': receipt}


def bind_transport(directory, settings, token, chat_id):
    """Cada destinatario conserva un historial separado del buzón de pruebas."""
    target = 'local'
    if settings['transport'] == 'telegram':
        target = hashlib.sha256(f'{token.split(":")[0]}:{chat_id}'.encode()).hexdigest()
    binding = {'transport': settings['transport'], 'target': target}
    path = directory / 'transport.json'
    if path.exists():
        if json.loads(path.read_text(encoding='utf-8')) != binding:
            raise ValueError('Utiliza otro directorio de datos para cambiar el destinatario o transporte.')
    else:
        write_json(path, binding)


def run(settings, directory, credentials, once=False, run_seconds=None):
    """Un único bucle ejecuta las tareas en orden; no crea tareas paralelas."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    token, chat_id = None, None
    if settings['transport'] == 'telegram':
        token, chat_id = read_credentials(credentials)
    lock = acquire_lock(directory / 'runner.lock')
    connection = None
    try:
        bind_transport(directory, settings, token, chat_id)
        connection = storage.open_database(directory / 'news.sqlite3')
        started = time.monotonic()
        next_poll = started
        evidence = {'started_at': datetime.now(UTC).isoformat(), 'transport': settings['transport'],
                    'settings': settings, 'sources': [], 'deliveries': [], 'polls': 0, 'schedule_checks': 0}
        try:
            while True:
                changed = False
                if time.monotonic() >= next_poll:
                    evidence['sources'] = collect_news(connection, settings)
                    evidence['polls'] += 1
                    next_poll = time.monotonic() + settings['poll_seconds']
                    changed = True
                outcome = deliver_due(connection, settings, directory, token, chat_id)
                evidence['schedule_checks'] += 1
                if outcome:
                    evidence['deliveries'].append(outcome)
                    evidence['deliveries'] = evidence['deliveries'][-100:]
                    print(json.dumps(outcome, ensure_ascii=True), flush=True)
                    changed = True
                if changed:
                    export_report(connection, directory, settings['timezone'], evidence)
                elapsed = time.monotonic() - started
                if once or (run_seconds is not None and elapsed >= run_seconds):
                    break
                wait_seconds = settings['check_seconds']
                if run_seconds is not None:
                    wait_seconds = min(wait_seconds, max(0, run_seconds - elapsed))
                time.sleep(wait_seconds)
        finally:
            evidence['finished'] = True
            export_report(connection, directory, settings['timezone'], evidence)
    finally:
        if connection is not None:
            connection.close()
        lock.close()
    return evidence


def main():
    parser = argparse.ArgumentParser(description='Noticias RO: lectura RSS y resúmenes programados.')
    parser.add_argument('--config', type=Path, default=ROOT / 'config' / 'example.json')
    parser.add_argument('--data-dir', type=Path, default=ROOT / 'data')
    parser.add_argument('--credentials', type=Path, default=ROOT / 'config' / '.env')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--once', action='store_true')
    modes.add_argument('--run-seconds', type=int)
    args = parser.parse_args()
    try:
        if args.run_seconds is not None and args.run_seconds < 1:
            raise ValueError('La duración debe ser positiva.')
        settings = load_settings(args.config)
        run(settings, args.data_dir, args.credentials, args.once, args.run_seconds)
    except KeyboardInterrupt:
        print('Proceso detenido. El historial permanece guardado.')
        return 0
    except Exception as error:
        print(f'No se pudo completar la ejecución ({type(error).__name__}). Revisa configuración y conexión.')
        return 2
    print('Resultados: ' + str(args.data_dir / 'index.html'))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
