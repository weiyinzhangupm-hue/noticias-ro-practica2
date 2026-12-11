"""Resume el historial y genera dos gráficos y una página de resultados."""
import html
from datetime import datetime, timezone
from pathlib import Path

from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg

from runtime import write_json
from storage import statistics


def export_report(connection, directory, timezone_name, evidence):
    directory = Path(directory)
    now = datetime.now(timezone.utc)
    analysis = statistics(connection, now, timezone_name)
    evidence['exported_at'] = now.isoformat()
    evidence['analysis'] = analysis
    write_json(directory / 'evidence.json', evidence)

    figure = Figure(figsize=(10, 4.5), layout='constrained')
    FigureCanvasAgg(figure)
    daily_chart, source_chart = figure.subplots(1, 2)
    days = analysis['by_day']
    dates = [day['date'][5:] for day in days]
    daily_chart.plot(dates, [day['collected'] for day in days], marker='o', label='Recibidos')
    daily_chart.plot(dates, [day['matched'] for day in days], marker='o', label='Coinciden')
    daily_chart.set_title('Artículos por fecha de recepción')
    daily_chart.legend()
    sources = analysis['by_source']
    source_chart.barh(list(sources), list(sources.values()))
    source_chart.set_title('Fuentes (pueden solaparse)')
    figure.suptitle('Noticias RO · Estadísticas de los últimos 7 días')
    figure.savefig(directory / 'statistics.png', dpi=140)

    labels = {'collected': 'Recibidos', 'matched': 'Coinciden', 'filtered': 'Filtrados',
              'pending': 'Pendientes', 'sending': 'En proceso', 'sent': 'Enviados', 'unknown': 'Sin confirmar'}
    rows = []
    for key, label in labels.items():
        rows.append(f'<tr><td>{label}</td><td>{analysis["totals"].get(key, 0)}</td></tr>')
    inbox_links = []
    for path in sorted((directory / 'inbox').glob('*.html'), reverse=True):
        name = html.escape(path.name, quote=True)
        inbox_links.append(f'<li><a href="inbox/{name}">{name}</a></li>')
    mode = 'Telegram' if evidence['transport'] == 'telegram' else 'Buzón local'
    page = ('<!doctype html><html lang="es"><meta charset="utf-8"><title>Noticias RO</title>'
            '<style>body{max-width:950px;margin:40px auto;padding:0 20px;font:16px/1.6 Arial;color:#252525}'
            'td{padding:3px 25px 3px 0}img{max-width:100%}a{color:#17547a}</style>'
            f'<h1>Noticias RO</h1><p>Transporte: {mode}. Actualizado: {now:%d/%m/%Y %H:%M UTC}</p>'
            '<p>Noticias recibidas en los últimos 7 días y su estado actual. Una confirmación de la API '
            'no acredita la lectura del mensaje.</p><table>' + ''.join(rows) + '</table>'
            '<img src="statistics.png" alt="Noticias por día y por fuente">'
            '<h2>Buzón local</h2><ul>' + ''.join(inbox_links) + '</ul>'
            '<p><a href="evidence.json">Registro de ejecución</a></p></html>')
    (directory / 'index.html').write_text(page, encoding='utf-8')
