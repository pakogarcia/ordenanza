# 🏛️ OrdenanzaCordoba — Bot Inteligente y Web de Oposiciones en Telegram

[![Enviar Test Oposiciones a Telegram](https://github.com/pakogarcia/ordenanza/actions/workflows/enviar_test.yml/badge.svg)](https://github.com/pakogarcia/ordenanza/actions/workflows/enviar_test.yml)
[![Web de Repaso](https://img.shields.io/badge/Web%20GitHub%20Pages-Aula%20de%20Repaso-14365D?logo=githubpages&logoColor=white)](https://pakogarcia.github.io/ordenanza/)
[![Telegram Bot](https://img.shields.io/badge/Telegram-@ordenayuncordoba__bot-26A5E4?logo=telegram&logoColor=white)](https://t.me/ordenayuncordoba_bot)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Google Gemini](https://img.shields.io/badge/IA-Google%20Gemini-8E75B2?logo=googlegemini&logoColor=white)](https://ai.google.dev/)
[![SQLite](https://img.shields.io/badge/Base%20de%20Datos-SQLite-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Security AES-128](https://img.shields.io/badge/Seguridad-AES--128%20Fernet-2EA44F?logo=letsencrypt&logoColor=white)](#%EF%B8%8F-seguridad-y-privacidad-rgpd)

> ✨ **Proyecto creado por [Pako García](https://github.com/pakogarcia)** para el entrenamiento diario de opositores a **Ordenanza / Subalterno del Ayuntamiento de Córdoba** y Administración Pública.

---

## 🎯 ¿Qué hace este proyecto?

**OrdenanzaCordoba** combina un **bot automatizado en Telegram (`@ordenayuncordoba_bot`)** con una **Web interactiva de Repaso y Simulacros en GitHub Pages** ([pakogarcia.github.io/ordenanza](https://pakogarcia.github.io/ordenanza/)).

Transforma los PDFs oficiales del temario en una base de datos estructurada (607 artículos/bloques repartidos en 14 documentos) y genera **baterías diarias de preguntas tipo test** adaptadas al nivel real de Ordenanza (Agrupación Profesional), con **repaso personalizado de fallos** y **Liga Semanal gamificada**.

---

## 🌐 Aula Web de Repaso y Simulacros (GitHub Pages)

👉 **Acceso directo:** **[https://pakogarcia.github.io/ordenanza/](https://pakogarcia.github.io/ordenanza/)**

- **Sincronización automática:** Cada tanda diaria del bot exporta las preguntas únicas a `docs/preguntas.json` mediante `6_exportar_web.py` (actualmente **1.127 preguntas** sin duplicados).
- **3 Modos de entrenamiento:**
  - 📖 **Estudio Inmediato:** corrección al instante con su artículo y explicación jurídica.
  - ⏱️ **Simulacro Oficial:** cronómetro y puntuación real de examen (`+1,00` acierto / `-0,25` fallo) con nota sobre `10` y revisión final.
  - 🔄 **Repasar Mis Fallos:** guarda tus aciertos y fallos localmente en tu navegador (`localStorage`, sin cuentas ni contraseñas).
- **Filtro por Tema:** repasa un tema concreto (ej. *Máquinas de reprografía y papel*, *Constitución*, *LBRL*, *TREBEP*...) o todos mezclados.

---

## 🚀 Características del Bot de Telegram

- 📚 **Procesamiento multitema (`1_procesar_pdf.py`):**
  Extrae y limpia el texto de los PDFs con ordenación visual (`sort=True`), detecta artículos (incluidos `bis`/`ter` y títulos en línea) o corta por bloques conceptuales (`Idea clave:`), generando el desglose completo en `inventario_temario.txt`.
- ⚖️ **Nivel real de Ordenanza + Moldes oficiales (`2_generar_test.py` + `ejemplos_clase.txt`):**
  Usa **Google Gemini** con esquemas estructurados (`Pydantic`) situando siempre la norma y el artículo en el enunciado, con barajado criptográfico de las 4 opciones (`secrets.SystemRandom`) y respaldo automático con `banco_preguntas` ante cortes temporales de la API.
- 🔄 **Repaso 100 % Personalizado por Suscriptor (`fallos_usuario` + `banco_preguntas`):**
  Cada opositor tiene su propia cola privada de fallos con **enfriamiento de 48 horas**. Si un usuario falla un artículo, se le vuelve a preguntar solo a él (`🔄 [Repaso]`) reutilizando preguntas no vistas de la caché `banco_preguntas` (coste `0,00 €`).
- 🏆 **Liga Semanal Gamificada (Podio `🥇🥈🥉`, Medallas y Top 3 Artículos Trampa):**
  - Puntuación oficial de examen (`+1,00` acierto / `-0,25` fallo) e insignias (`🎯` Francotirador ≥ 85 %, `🔥` Constancia ≥ 5 días).
  - **💀 Top 3 Artículos Trampa:** ranking anónimo semanal de los 3 artículos con mayor tasa de error en el grupo.
- 📊 **Informe Semanal Individual (Domingos 20:00 h y `/estadisticas`):**
  Desglose privado por cada Tema con semáforo (`🟢`, `🟡`, `🔴`) y listado de los artículos fallados esa semana.
- 💡 **«TIP DE HOY» al cierre de la jornada (20:00 h):**
  Píldora diaria inédita con la idea clave de un precepto, la trampa típica de tribunal y una regla mnemotécnica.

---

## 🛡️ Seguridad y Privacidad (RGPD)

El módulo de auditoría continua (`5_auditoria_seguridad.py`, **14 controles automáticos**) se ejecuta antes de cada subida y en cada ejecución de GitHub Actions:
- 🔒 **Cifrado AES-128 (`Fernet`):** Todos los nombres y alias de suscriptores en `temario.db` se guardan cifrados (`ENC:...`).
- 🌐 **Exportación web sin datos personales:** `docs/preguntas.json` contiene únicamente preguntas anónimas, sin `chat_id`, sin nombres y sin claves.
- 🏷️ **Privacidad en el Podio Público:** El ranking muestra solo nombre corto e inicial (ej. `Pako G.`) y permite usar `/alias` o `/anonimo` en cualquier momento.
- 🧹 **Purga dominical RGPD y bajas:** Soporte nativo para `/baja`, `/stop` y eliminación completa de todos los registros de usuarios que bloqueen el bot (`purgar_usuarios_inactivos`).
- 🕵️ **Enmascaramiento en logs y SQL parametrizado:** Los registros en la nube ocultan los IDs (`***XXXX`) y todas las consultas SQL usan parámetros seguros.

---

## ⏰ Horario de envíos automáticos

| Franja | Hora | Contenido del envío |
| :--- | :---: | :--- |
| ☀️ **Mañana** | **09:00 h** | Cabecera personalizada + **5 preguntas** (incluye repasos personales `🔄` + 1 en negativo + 1 caso práctico) |
| 🕑 **Mediodía** | **14:00 h** | Cabecera personalizada + **5 preguntas** (incluye repasos personales `🔄` + 1 en negativo + 1 caso práctico) |
| 🌙 **Noche** | **20:00 h** | Cabecera personalizada + **5 preguntas** + **💡 TIP DE HOY** *(+ **📊 Informe Semanal**, **🏆 Podio de la Liga** y **🧹 Purga RGPD** los domingos)* |

---

## 📱 Comandos disponibles en Telegram (`@ordenayuncordoba_bot`)

- **`/start`** — Activa o reactiva tu suscripción gratuita.
- **`/estadisticas`** — Recibe tu informe individual de aciertos y fallos por tema.
- **`/ranking`** — Consulta la clasificación provisional de la Liga Semanal y el Top 3 de artículos trampa.
- **`/alias TuApodo`** — Personaliza el nombre con el que apareces en el podio.
- **`/anonimo`** / **`/visible`** — Oculta o vuelve a mostrar tu nombre en el podio público.
- **`/baja`** (o **`/stop`**) — Pausa el envío de tests en cualquier momento.

---

## 🗂️ Estructura del repositorio

```text
├── .github/workflows/
│   └── enviar_test.yml        # Ejecución en la nube (disparada por Google Apps Script) + export web + auditoría
├── docs/
│   ├── index.html             # Aplicación Web interactiva en GitHub Pages (Estudio, Simulacro y Fallos)
│   └── preguntas.json         # Banco público de preguntas únicas (0 datos personales)
├── 1_procesar_pdf.py          # Extractor multitema (artículos y bloques Idea clave) + inventario
├── 2_generar_test.py          # Motor IA, repaso personalizado, Liga Semanal, Informe, TIP y purga RGPD
├── 3_ver_suscriptores.py      # Visualización local descifrada de suscriptores activos
├── 4_ver_estadisticas.py      # Panel local de rendimiento individual y repasos pendientes
├── 5_auditoria_seguridad.py   # Auditoría automatizada (14 controles: BD, AES, RGPD, web y secretos)
├── 6_exportar_web.py          # Exportador seguro de banco_preguntas hacia docs/preguntas.json
├── 7_auditoria_banco.py       # Auditoría y limpieza de banco_preguntas (norma/artículo y campo oculta)
├── ejemplos_clase.txt         # Preguntas reales de convocatorias oficiales de Ordenanza/Conserje
├── actualizar_temario.bat     # Procesa nuevos PDFs, pasa la auditoría de seguridad y sube a GitHub
├── ver_temario.bat            # Muestra el inventario completo de artículos por tema
├── ver_suscriptores.bat       # Muestra el listado de suscriptores activos
├── ver_estadisticas.bat       # Muestra estadísticas individuales y repasos pendientes
├── auditoria_seguridad.bat    # Ejecuta manualmente la auditoría completa de seguridad
├── inventario_temario.txt     # Desglose actualizado (14 temas cargados, 607 bloques/artículos, 1038 preguntas activas en web)
├── temario.db                 # Base de datos SQLite cifrada (usuarios, banco de preguntas y estadísticas)
├── requirements.txt           # Dependencias del proyecto
└── .env.example               # Plantilla de variables de entorno
```

---

## 📥 Origen de la modalidad `importada`

- Las **218 preguntas** con `modalidad = 'importada'` (todas de **Tema 1 · Constitución Española**) proceden del cuestionario propio aportado en formato `.docx` el 20/12/2026 (*Cuestionario de Constitución Española*, elaborado con patrones de exámenes oficiales de Auxiliar, Ordenanza y Subalterno), importadas directamente a `banco_preguntas` para ampliar el banco web y el caché de repasos a coste `0 €`.
- Al pasarlas por el validador de norma/artículo y `7_auditoria_banco.py`, **211** quedaron activas y **7** quedaron marcadas con `oculta = 1` por corresponder a artículos no incluidos en el PDF actual de Constitución (`Art. 69.3` y `Arts. 156–158`, IDs `780` y `982–987`).

---

<p align="center">
  Desarrollado con ❤️ por <strong>Pako García</strong> para los futuros Ordenanzas del Ayuntamiento de Córdoba.
</p>
