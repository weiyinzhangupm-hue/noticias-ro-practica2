# Noticias RO · Práctica 2

Lector de noticias en español con RSS reales de EL PAÍS, BBC Mundo, Xataka y RTVE (Política). Permite elegir fuentes, filtrar por palabras clave y exclusiones, consultar los motivos de selección y comparar las estadísticas del lote actual.

Las preferencias se guardan en el navegador. El servidor recibe únicamente los identificadores de las fuentes seleccionadas y no almacena los intereses del usuario. No hacen falta claves de API para leer las noticias.

## Estado de la demo

La web es una demostración interactiva independiente del programa Python. La hora del resumen y el reloj sirven para una simulación: no hay envíos reales, tareas en segundo plano ni historial de entregas persistente en esta versión web. Cada prueba vuelve a evaluar el lote actual.

Cada fuente aporta hasta 40 artículos del RSS. La caché dura 5 minutos y las actualizaciones manuales tienen un intervalo mínimo de 30 segundos. Si una fuente falla, se indica por separado; cuando se reutilizan datos anteriores, también se muestra su fecha. Los títulos y las descripciones proceden del RSS original, sin traducción ni reescritura. Los enlaces llevan al medio original.

## Desarrollo local

Requisitos: Node.js 24, pnpm 11.25.0 y `tar` disponible en el terminal.

```powershell
pnpm install --frozen-lockfile
pnpm test
pnpm build
pnpm validate
pnpm dev
```

La vista local se abre en http://127.0.0.1:8788. El puerto puede cambiarse con `NEWS_PREVIEW_PORT`.

`pnpm build` genera `dist/server/index.js`, un Worker ESM que incluye la página, los estilos, las reglas de filtrado y un archivo descargable con el código fuente. No necesita almacenamiento externo, base de datos ni variables secretas para esta demo.

## Publicar en Cloudflare Workers

Wrangler está incluido entre las dependencias de desarrollo. Después de instalar las dependencias, inicia sesión y publica:

```powershell
pnpm exec wrangler login
pnpm exec wrangler whoami
pnpm test
pnpm exec wrangler deploy
```

El despliegue ejecuta la compilación definida en `wrangler.jsonc`. El nombre del Worker es `noticias-ro`; `workers_dev: true` habilita su dirección pública. Wrangler muestra la URL exacta después de publicar. No hay un formulario de inicio de sesión para los visitantes. La cuenta de Cloudflare sólo se utiliza para administrar y actualizar el despliegue.

`preview_urls: false` desactiva las direcciones adicionales de vista previa. No se configura Cloudflare Access para la dirección pública de esta demo. Comprueba el acceso desde una sesión sin iniciar antes de compartir el enlace.

No escribas tokens ni credenciales en `wrangler.jsonc`, en el código o en el informe. Los archivos locales de entorno, los datos de Wrangler y las dependencias están excluidos del control de versiones.

Después de publicar, comprueba la página principal, `/api/health`, la lectura de las cuatro fuentes, los filtros, el reloj simulado y la descarga de `/codigo.tar.gz`.

## Relación con el proyecto Python

El programa Python simplificado se encuentra en `../noticias-ro` durante el desarrollo y en `codigo/noticias-ro` dentro de la entrega. Ese programa realiza los envíos reales a Telegram y conserva el historial en SQLite. Esta web adapta las reglas a JavaScript para usar la demostración desde un enlace; sus preferencias no modifican la configuración del programa Python. `GUIA_WEB.txt` explica el orden de lectura del código y las variables principales.

`reference/python_rules.py` conserva las reglas Python utilizadas como referencia. `scripts/generate-parity.py` genera los casos de comparación y los datos Unicode con Python 3.12. Las pruebas comparan puntuación, exclusiones, límites de palabras y normalización de enlaces.

## Fuentes y licencia

- EL PAÍS: https://elpais.com/info/rss/
- BBC Mundo: https://feeds.bbci.co.uk/mundo/rss.xml
- Xataka: https://www.xataka.com/xataka/suscribete-a-xataka
- RTVE Política: https://www.rtve.es/api/tematicas/1161/noticias.rss

Base del curso: [Rongronggg9/RSS-to-Telegram-Bot](https://github.com/Rongronggg9/RSS-to-Telegram-Bot), commit `654e172a117dfdb396d165e31b5e26747b267340`. Se conserva su licencia AGPLv3+; las ampliaciones y esta adaptación se distribuyen bajo la misma licencia. `LICENSE` contiene el texto completo. La web ofrece su código fuente en `/codigo.tar.gz`, incluida la configuración necesaria para compilar y desplegar esta versión. Las noticias pertenecen a sus respectivos medios y se muestran con atribución y enlace.
