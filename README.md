# Noticias RO · Práctica 2

**WEIYIN ZHANG · RO · CIT41 · ETSISI-UPM · Curso 2026–2027**

Programa en Python que recoge noticias de RSS, las filtra según los intereses del usuario y entrega un boletín por Telegram o en un buzón local. Guarda el historial en SQLite y genera estadísticas. Incluye una demostración web independiente para probar las fuentes y los filtros.

## Entrega

- [ZIP de la entrega completa](entrega/RO_Practica2_WEIYIN_ZHANG.zip)
- [Memoria en PDF, de cinco páginas](Memoria_Practica2_WEIYIN_ZHANG.pdf)
- [Instrucciones de la entrega](LEEME.txt)
- [Demostración web pública](https://noticias-ro.ro-noticias-personalizadas.workers.dev)

Los archivos de la entrega se conservan sin cambios respecto al ZIP final. Este repositorio añade esta página, una licencia y reglas de exclusión en la raíz, además de una copia del ZIP para facilitar su descarga.

## Funciones

- Lectura de RSS reales de EL PAÍS, BBC Mundo, Xataka y RTVE Política.
- Selección por palabras clave, exclusiones y puntuación de coincidencias.
- Detección de noticias repetidas e historial de envíos.
- Boletín diario a una hora configurable o entrega inmediata de noticias pendientes.
- Envío mediante la API de Telegram o creación de un boletín HTML local.
- Estadísticas por fecha, fuente y estado de las noticias.

La web permite elegir fuentes, modificar intereses y exclusiones y examinar resultados y gráficos. **El horario de la web es una simulación: no controla el programa Python ni los envíos de Telegram.** El robot debe permanecer ejecutándose en un equipo conectado para comprobar el horario real.

## Programa Python

Requisito: Python 3.12. Desde la raíz del repositorio, en Windows:

```powershell
cd codigo/noticias-ro
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe main.py --once
```

La configuración de ejemplo utiliza un buzón local y fija el resumen a las 20:00 de Europe/Paris. `--once` recoge noticias, comprueba el horario una vez y termina; antes de esa hora no entrega el boletín. Los resultados se consultan en `data/index.html`.

Para probar una entrega local inmediata, copia `config/example.json` a `config/local.json`, cambia `digest_time` a `"00:00"` y ejecuta:

```powershell
.venv\Scripts\python.exe main.py --config config/local.json --data-dir data-local --once
```

Para Telegram, completa localmente `config/.env` a partir de `config/.env.example`, con `TOKEN` y `TELEGRAM_CHAT_ID`, y utiliza una copia de la configuración con `transport` igual a `"telegram"`. Las credenciales y los historiales privados no se incluyen en el repositorio.

[README del programa](codigo/noticias-ro/README.txt): instalación en Windows, Linux y macOS, configuración, horarios y tratamiento de errores. [Guía del código](codigo/noticias-ro/GUIA_DEFENSA.txt): funciones, variables y decisiones.

## Demostración web

Requisitos: Node.js 24, pnpm 11.25.0 y `tar` disponible en el terminal.

Desde la raíz del repositorio:

```powershell
cd web
pnpm install --frozen-lockfile
pnpm test
pnpm build
pnpm validate
pnpm dev
```

La vista local se abre en `http://127.0.0.1:8788`. Las instrucciones de despliegue están en [web/README.md](web/README.md). [GUIA_WEB.txt](web/GUIA_WEB.txt) explica su funcionamiento.

## Comprobaciones incluidas

La revisión del 11 de diciembre de 2026 registró 57 pruebas Python y 38 pruebas web correctas, además de la compilación y validación de la web. Los resultados están en [evidencias/revision_final.json](evidencias/revision_final.json). La carpeta `evidencias/` también conserva las comprobaciones anteriores de RSS, envío programado y reinicio; las fechas se indican en cada registro.

`MANIFEST.json` contiene las huellas SHA-256 de los archivos originales de la entrega. El ZIP descargable tiene esta huella:

```text
cc494904d71b6304d49e61d87923a33bc91d0c741ca581eefc491de9a3b9aabd
```

## Procedencia y licencia

El proyecto partió de [RSS-to-Telegram-Bot, de Rongronggg9](https://github.com/Rongronggg9/RSS-to-Telegram-Bot), commit `654e172a117dfdb396d165e31b5e26747b267340`. La versión entregada utiliza un ejecutor síncrono para un solo lector y no ejecuta el gestor multiusuario ni Telethon del proyecto original.

Se conserva la licencia **AGPLv3+**; el texto completo está en [LICENSE](LICENSE). Las bibliotecas se instalan como dependencias. Las noticias pertenecen a los medios indicados y conservan sus enlaces originales.
