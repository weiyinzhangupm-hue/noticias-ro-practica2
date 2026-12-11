"""Historial de un lector: noticias, resúmenes e intentos rechazados."""

import json
import math
import sqlite3
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from filters import score_article


SCHEMA = """
CREATE TABLE IF NOT EXISTS deliveries (
    id INTEGER PRIMARY KEY, period TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK(status IN ('sending','sent','failed','unknown')),
    article_ids TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
    error TEXT NOT NULL DEFAULT '', attempts INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS articles (
    article_id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL, summary TEXT NOT NULL, url TEXT NOT NULL,
    source TEXT NOT NULL, published_at TEXT, received_at TEXT NOT NULL,
    accepted INTEGER NOT NULL CHECK(accepted IN (0,1)), score REAL NOT NULL,
    matched TEXT NOT NULL, reasons TEXT NOT NULL,
    source_ids TEXT NOT NULL, sources TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','filtered','sending','sent','unknown')),
    delivery_id INTEGER REFERENCES deliveries(id), delivered_at TEXT
);
CREATE TABLE IF NOT EXISTS delivery_failures (
    id INTEGER PRIMARY KEY, delivery_id INTEGER NOT NULL REFERENCES deliveries(id),
    occurred_at TEXT NOT NULL, error TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS articles_received ON articles(received_at);
CREATE INDEX IF NOT EXISTS articles_delivery ON articles(delivery_id);
PRAGMA user_version=1;
"""


def utc_text(moment):
    """Guardar todas las fechas en UTC y con la misma precisión."""
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError('La fecha debe incluir una zona horaria.')
    return moment.astimezone(timezone.utc).isoformat(timespec='microseconds')


def open_database(path):
    """Abrir el historial; un envío interrumpido tiene resultado desconocido."""
    if str(path) != ':memory:':
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=5)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute('PRAGMA foreign_keys=ON')
        version = connection.execute('PRAGMA user_version').fetchone()[0]
        if version not in (0, 1):
            raise ValueError('Versión de base de datos no compatible.')
        columns = connection.execute('PRAGMA table_info(articles)').fetchall()
        if columns and 'article_id' not in [column['name'] for column in columns]:
            raise ValueError('El historial pertenece a otra versión. Usa otro directorio de datos.')
        connection.executescript(SCHEMA)
        with connection:
            connection.execute("UPDATE articles SET status='unknown' WHERE status='sending'")
            connection.execute(
                "UPDATE deliveries SET status='unknown',finished_at=?,error=? WHERE status='sending'",
                (utc_text(datetime.now(timezone.utc)), 'Ejecución interrumpida durante el envío'),
            )
    except BaseException:
        connection.close()
        raise
    return connection


def decision_values(decision):
    """Preparar los cuatro campos calculados por el filtro."""
    if not isinstance(decision['accepted'], bool) or not math.isfinite(decision['score']):
        raise ValueError('Decisión de filtrado no válida.')
    return (int(decision['accepted']), decision['score'],
            json.dumps(decision['matched'], ensure_ascii=False),
            json.dumps(decision['reasons'], ensure_ascii=False))


def save_article(connection, article, source_id, decision, now):
    """Insertar una noticia nueva o añadir otra fuente a una noticia conocida."""
    received_at = utc_text(now)
    with connection:
        previous = connection.execute('SELECT * FROM articles WHERE key=?', (article['key'],)).fetchone()
        if previous is not None:
            source_ids = json.loads(previous['source_ids'])
            sources = json.loads(previous['sources'])
            if source_id not in source_ids:
                source_ids.append(source_id)
            if article['source'] not in sources:
                sources.append(article['source'])
            connection.execute('UPDATE articles SET source_ids=?,sources=? WHERE article_id=?',
                               (json.dumps(source_ids), json.dumps(sources, ensure_ascii=False), previous['article_id']))
            return False
        published_at = article.get('published_at')
        if published_at:
            published = datetime.fromisoformat(published_at.replace('Z', '+00:00'))
            if published.tzinfo is None:
                published = published.replace(tzinfo=timezone.utc)
            published_at = utc_text(published)
        status = 'pending' if decision['accepted'] else 'filtered'
        connection.execute(
            'INSERT INTO articles(key,title,summary,url,source,published_at,received_at,'
            'accepted,score,matched,reasons,source_ids,sources,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (article['key'], article['title'], article['summary'], article['url'], article['source'],
             published_at, received_at, *decision_values(decision), json.dumps([source_id]),
             json.dumps([article['source']], ensure_ascii=False), status),
        )
    return True


def refresh_pending(connection, keywords, excluded):
    """Aplicar las preferencias actuales solo a las noticias pendientes."""
    pending_articles = connection.execute("SELECT * FROM articles WHERE status='pending'").fetchall()
    with connection:
        for article in pending_articles:
            decision = score_article(article['title'], article['summary'], keywords, excluded)
            status = 'pending' if decision['accepted'] else 'filtered'
            connection.execute(
                'UPDATE articles SET accepted=?,score=?,matched=?,reasons=?,status=? WHERE article_id=?',
                (*decision_values(decision), status, article['article_id']),
            )


def candidates(connection, now, source_ids, max_items=10):
    """Elegir pendientes recientes, de mayor a menor puntuación."""
    if isinstance(max_items, bool) or not isinstance(max_items, int) or max_items < 0:
        raise ValueError('El máximo de noticias debe ser un entero no negativo.')
    if max_items == 0 or not source_ids:
        return []
    recent_articles = connection.execute(
        "SELECT * FROM articles WHERE status='pending' AND accepted=1 AND received_at>=? AND received_at<=? "
        'ORDER BY score DESC,COALESCE(published_at,received_at) DESC,article_id DESC',
        (utc_text(now - timedelta(days=7)), utc_text(now)),
    ).fetchall()
    selected_articles = []
    for row in recent_articles:
        article = dict(row)
        for field in ('source_ids', 'sources', 'matched', 'reasons'):
            article[field] = json.loads(article[field])
        if not set(source_ids).intersection(article['source_ids']):
            continue
        selected_articles.append(article)
        if len(selected_articles) == max_items:
            break
    return selected_articles


def get_delivery(connection, period):
    row = connection.execute('SELECT * FROM deliveries WHERE period=?', (period,)).fetchone()
    if row is None:
        return None
    delivery = dict(row)
    delivery['article_ids'] = json.loads(delivery['article_ids'])
    return delivery


def last_failure(connection):
    row = connection.execute('SELECT occurred_at FROM delivery_failures ORDER BY occurred_at DESC,id DESC LIMIT 1').fetchone()
    return row['occurred_at'] if row is not None else None


def claim_delivery(connection, period, article_ids, now):
    """Reservar el lote completo antes del envío; nunca reservarlo parcialmente."""
    if not period or not isinstance(period, str):
        raise ValueError('El período del envío no puede estar vacío.')
    unique_ids = []
    for article_id in article_ids:
        if isinstance(article_id, bool) or not isinstance(article_id, int) or article_id < 1:
            raise ValueError('Identificador de noticia no válido.')
        if article_id not in unique_ids:
            unique_ids.append(article_id)
    if not unique_ids:
        return None
    started_at = utc_text(now)
    placeholders = ','.join('?' for article_id in unique_ids)
    with connection:
        # La reserva y el cambio de estado forman una única transacción.
        connection.execute('BEGIN IMMEDIATE')
        previous = get_delivery(connection, period)
        if previous is not None and previous['status'] != 'failed':
            return None
        available = connection.execute(
            f"SELECT article_id FROM articles WHERE article_id IN ({placeholders}) AND status='pending' AND accepted=1",
            unique_ids,
        ).fetchall()
        if len(available) != len(unique_ids):
            return None
        if previous is None:
            cursor = connection.execute(
                "INSERT INTO deliveries(period,status,article_ids,started_at) VALUES(?,'sending',?,?)",
                (period, json.dumps(unique_ids), started_at),
            )
            delivery_id = cursor.lastrowid
        else:
            delivery_id = previous['id']
            connection.execute(
                "UPDATE deliveries SET status='sending',article_ids=?,started_at=?,finished_at=NULL,error='',"
                'attempts=attempts+1 WHERE id=?', (json.dumps(unique_ids), started_at, delivery_id),
            )
        connection.execute(
            f"UPDATE articles SET status='sending',delivery_id=? WHERE article_id IN ({placeholders})",
            [delivery_id] + unique_ids,
        )
    return delivery_id


def finish_delivery(connection, delivery_id, status, now, error=''):
    """Guardar la confirmación, el rechazo o la falta de una respuesta segura."""
    if status not in ('sent', 'failed', 'unknown'):
        raise ValueError('Estado final de envío no válido.')
    finished_at = utc_text(now)
    with connection:
        delivery = connection.execute('SELECT * FROM deliveries WHERE id=?', (delivery_id,)).fetchone()
        if delivery is None:
            raise ValueError('El envío no existe.')
        if delivery['status'] == status:
            return
        if delivery['status'] != 'sending':
            raise ValueError('Solo se puede terminar un envío en curso.')
        connection.execute('UPDATE deliveries SET status=?,finished_at=?,error=? WHERE id=?',
                           (status, finished_at, error, delivery_id))
        if status == 'failed':
            connection.execute("UPDATE articles SET status='pending',delivery_id=NULL WHERE delivery_id=?", (delivery_id,))
            connection.execute('INSERT INTO delivery_failures(delivery_id,occurred_at,error) VALUES(?,?,?)',
                               (delivery_id, finished_at, error))
        else:
            delivered_at = finished_at if status == 'sent' else None
            connection.execute('UPDATE articles SET status=?,delivered_at=? WHERE delivery_id=?',
                               (status, delivered_at, delivery_id))


def statistics(connection, now, timezone_name, days=7):
    """Agrupar las noticias por fecha de recepción y mostrar su estado actual."""
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 90:
        raise ValueError('El período debe estar entre 1 y 90 días.')
    zone = ZoneInfo(timezone_name)
    utc_text(now)
    first_date = now.astimezone(zone).date() - timedelta(days=days - 1)
    since = utc_text(datetime.combine(first_date, time.min, zone))
    until = utc_text(now + timedelta(microseconds=1))
    articles = connection.execute('SELECT * FROM articles WHERE received_at>=? AND received_at<?', (since, until)).fetchall()
    failures = connection.execute('SELECT COUNT(*) FROM delivery_failures WHERE occurred_at>=? AND occurred_at<?', (since, until)).fetchone()[0]
    totals = dict.fromkeys(('collected', 'matched', 'filtered', 'pending', 'sending', 'sent', 'unknown'), 0)
    by_day = {}
    by_source = {}
    by_keyword = {}
    for article in articles:
        totals['collected'] += 1
        if article['accepted']:
            totals['matched'] += 1
        else:
            totals['filtered'] += 1
        if article['status'] != 'filtered':
            totals[article['status']] += 1
        date = datetime.fromisoformat(article['received_at']).astimezone(zone).date().isoformat()
        if date not in by_day:
            by_day[date] = {'date': date, 'collected': 0, 'matched': 0, 'sent': 0}
        by_day[date]['collected'] += 1
        by_day[date]['matched'] += article['accepted']
        by_day[date]['sent'] += article['status'] == 'sent'
        for source in set(json.loads(article['sources'])):
            by_source[source] = by_source.get(source, 0) + 1
        if article['accepted']:
            for keyword in set(json.loads(article['matched'])):
                by_keyword[keyword] = by_keyword.get(keyword, 0) + 1
    return {'totals': totals, 'by_day': [by_day[date] for date in sorted(by_day)],
            'by_source': dict(sorted(by_source.items())), 'by_keyword': dict(sorted(by_keyword.items())),
            'delivery_failures': failures, 'since': since, 'until': until, 'timezone': timezone_name}
