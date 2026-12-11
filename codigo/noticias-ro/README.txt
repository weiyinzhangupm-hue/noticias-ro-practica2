NOTICIAS RO
Práctica 2 de Robótica - WEIYIN ZHANG

El programa consulta RSS reales, selecciona noticias según intereses y exclusiones,
prepara un resumen y lo entrega a Telegram o a un buzón local. SQLite conserva las
noticias y los envíos entre ejecuciones. La página de resultados muestra el historial
y sus estadísticas. El programa utiliza un único bucle, sin tareas asíncronas.

1. INSTALACIÓN

Se utiliza Python 3.12. Ejecuta los comandos desde la carpeta que contiene main.py.
En Windows, con Python 3.12 disponible como python:

  python -m venv .venv
  .venv\Scripts\python.exe -m pip install -r requirements-lock.txt
  .venv\Scripts\python.exe -m unittest discover -s tests -v

Si tienes varias versiones, puedes crear el entorno con py -3.12 -m venv .venv.
En Linux o macOS:

  python3.12 -m venv .venv
  .venv/bin/python -m pip install -r requirements-lock.txt
  .venv/bin/python -m unittest discover -s tests -v

requirements.txt enumera las dependencias directas. requirements-lock.txt incluye
también sus dependencias transitivas con las versiones utilizadas en la entrega.
SQLite, las peticiones HTTP y las pruebas unittest pertenecen a la biblioteca
estándar. No hace falta instalar un servidor de base de datos.

2. PRIMERA PRUEBA SIN CUENTA

  .venv\Scripts\python.exe main.py --once

El ejemplo config/example.json utiliza el transporte local y fija el resumen a las
20:00 de Europe/Paris. --once recoge noticias, comprueba el horario una vez y sale.
Antes de las 20:00 habrá noticias pendientes, pero aún no se creará un resumen.
Abre data/index.html para ver los totales y el gráfico.

Para probar un resumen inmediatamente, copia config/example.json a config/local.json,
pon digest_time a "00:00" y ejecuta:

  .venv\Scripts\python.exe main.py --config config/local.json --data-dir data-local --once

Abre data-local/index.html y el archivo de la carpeta data-local/inbox/.
El buzón guarda HTML; no envía mensajes externos. Repetir el comando con el mismo
historial no vuelve a entregar el resumen diario ya confirmado.

3. ELEGIR NOTICIAS Y HORARIO

Edita la copia de configuración antes de iniciar el programa. Si está funcionando,
detenlo con Ctrl+C y vuelve a arrancarlo para cargar los cambios.

Campo            Significado
sources          Lista de fuentes: rtve-politica, elpais, xataka y bbc-mundo.
interests        Intereses separados por comas. Vacío admite toda noticia no excluida.
excluded         Palabras o frases que tienen prioridad sobre los intereses.
digest_time      Hora HH:MM del resumen diario. "off" significa ENVÍO INMEDIATO.
timezone         Zona IANA, por ejemplo Europe/Paris; incluye los cambios de hora.
poll_seconds     Espera entre el final de una recogida RSS y la siguiente: 30-86400 s.
check_seconds    Pausa entre iteraciones del bucle: 1-60 s.
max_items        Máximo de noticias candidatas por resumen: 1-10.
transport        "local" para el buzón o "telegram" para el envío externo.

Ejemplo de intereses: ciencia, energía, tecnología.
Ejemplo de exclusiones: patrocinado, publicidad.
Se admiten hasta 20 términos distintos por lista y 60 caracteres por término.
La palabra clear, escrita sola, vacía una lista de términos.

Con una hora HH:MM, el programa puede entregar un resumen por fecha local. Si se
inicia después de la hora elegida, intenta preparar el de ese día. Si no encuentra
noticias, sigue esperando en las siguientes comprobaciones. No envía resúmenes
vacíos. "off" desactiva la agrupación diaria: envía nuevas tandas pendientes en las
comprobaciones sucesivas. Para detener todos los envíos, termina el programa.

Los intereses se comprueban en el título y el resumen del RSS. Un término suma
3 puntos si aparece en el título; en caso contrario, 1 si aparece en el resumen.
Repetirlo no aumenta la puntuación. Una exclusión elimina la noticia aunque tenga
otros términos de interés. No se descargan ni se resumen los artículos completos.

4. TELEGRAM

Necesitas un bot de BotFather y haber iniciado una conversación privada con él.
Copia config/.env.example a config/.env y completa localmente:

  TOKEN=valor_obtenido_en_BotFather
  TELEGRAM_CHAT_ID=identificador_numerico_del_chat_privado

TELEGRAM_CHAT_ID es el ID positivo de tu chat, no el nombre de usuario ni el ID del
bot. Si ya se hizo el emparejamiento, utiliza el chat_id de la configuración privada
conservada en tu equipo. Para otra instalación, puede obtenerse de message.chat.id
en getUpdates de la Bot API después de enviar /start al propio bot. Comprueba que
corresponde a tu conversación privada. No se necesitan API_ID ni API_HASH.
Documentación de la API: https://core.telegram.org/bots/api#getupdates

No incluyas .env en una entrega, repositorio o página pública. Las variables TOKEN y
TELEGRAM_CHAT_ID del entorno, si existen, tienen prioridad sobre el archivo .env.

Copia config/example.json a config/telegram.json, cambia transport a "telegram"
y elige la hora. Para funcionamiento continuo:

  .venv\Scripts\python.exe main.py --config config/telegram.json --data-dir data-telegram

Para observar una prueba de tres minutos, elige una hora próxima y utiliza:

  .venv\Scripts\python.exe main.py --config config/telegram.json --data-dir data-telegram --run-seconds 180

La duración se comprueba entre iteraciones. Una petición en curso o la generación
de gráficos pueden alargarla. La entrega tampoco promete un segundo exacto: las
fuentes se leen una detrás de otra y los tiempos de red influyen en la comprobación.
El equipo debe permanecer encendido, conectado y sin suspensión. El enlace web
público no mantiene en marcha este proceso Python.

5. HISTORIAL Y RESULTADOS

Cada directorio de datos contiene:

  news.sqlite3     Noticias, resúmenes y rechazos del transporte.
  transport.json  Identifica el transporte y destinatario, sin guardar el token.
  runner.lock     Impide ejecutar dos procesos sobre el mismo historial.
  evidence.json   Configuración utilizada, fuentes, resultados y estadísticas.
  statistics.png  Noticias por fecha de recepción y distribución por fuente.
  index.html      Página local de resultados.
  inbox/          Resúmenes HTML del transporte local, si los hay.

Para pasar del buzón a Telegram o cambiar de destinatario, usa otro directorio de
datos. El esquema simplificado también necesita un directorio diferente del usado
por la versión anterior; esta no se modifica ni se migra automáticamente.
Conserva el mismo directorio al reiniciar una ejecución normal para mantener la
protección frente a repeticiones. Un directorio nuevo comienza un historial vacío.

Estados de una noticia:
  pending   Coincide con los intereses y espera su entrega.
  filtered  Fue descartada por las reglas.
  sending   Está reservada para una entrega en curso.
  sent      El transporte confirmó la entrega.
  unknown   La respuesta no permite confirmar si se entregó.

Un rechazo explícito permite reintentar después de cinco minutos. Un resultado
desconocido no se reintenta automáticamente: podría duplicar un mensaje recibido.
Al reiniciar, una entrega interrumpida pasa a unknown. Esta precaución puede dejar
una noticia sin entregar; no equivale a una garantía de entrega exactamente una vez.
Solo se marcan como enviadas las noticias que caben en el mensaje. El límite de
longitud puede hacer que se incluyan menos de max_items; las restantes esperan.

Las estadísticas agrupan noticias únicas por su fecha de recepción y muestran su
estado actual. La ventana predeterminada abarca siete fechas del calendario local.
Una noticia puede aparecer en varias fuentes o coincidir con varios intereses;
por eso la suma de esas categorías puede superar el total de noticias únicas.
La confirmación de Telegram acredita la aceptación de la API, no la lectura humana.

Al cambiar los intereses, Python vuelve a evaluar solo las noticias pendientes.
Las noticias filtradas y el historial de entregas conservan su decisión anterior.
Usa un directorio de prueba diferente para comparar configuraciones desde cero.

6. WEB INTERACTIVA

La carpeta web/ de la entrega contiene una demostración independiente en español.
Permite elegir fuentes, probar intereses y exclusiones, inspeccionar los motivos y
ver los gráficos del lote actual. Guarda las preferencias en el navegador.
Su reloj es una simulación: no modifica config/example.json ni el horario real de
Telegram. Cada cambio vuelve a evaluar el lote completo, a diferencia del historial
persistente del robot. La web y Python mantienen la misma regla de puntuación.

Demostración pública:
https://noticias-ro.ro-noticias-personalizadas.workers.dev

Para ejecutar o desplegar esa parte, sigue web/README.md y web/GUIA_WEB.txt.
El acceso a la demostración no requiere una cuenta de Telegram.

7. CÓDIGO Y PROCEDENCIA

Orden de lectura recomendado: main.py, feeds.py, filters.py, storage.py, delivery.py,
statistics_report.py y runtime.py. GUIA_DEFENSA.txt explica el flujo, las variables
y las decisiones que conviene poder justificar con ejemplos.

El proyecto partió de RSS-to-Telegram-Bot, de Rongronggg9:
https://github.com/Rongronggg9/RSS-to-Telegram-Bot
Versión de referencia: 654e172a117dfdb396d165e31b5e26747b267340.

La versión de esta carpeta utiliza un ejecutor síncrono de un solo usuario y adapta
las reglas de personalización desarrolladas durante el proyecto. No incluye ni
ejecuta el gestor multiusuario, Telethon o la base de datos del programa original.
Se conservan la procedencia y la licencia AGPLv3+ en LICENSE. Las bibliotecas se
instalan como dependencias; sus implementaciones no forman parte del código propio.
Las noticias pertenecen a los medios indicados y conservan sus enlaces originales.
