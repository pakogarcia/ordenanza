import base64
from datetime import datetime, timezone
import hashlib
import json
import os
import random
import re
import secrets
import sqlite3
import sys
import time
from cryptography.fernet import Fernet, InvalidToken
import requests
from dotenv import load_dotenv
from google import genai
from google.genai import errors, types
from pydantic import BaseModel, Field


DB_PATH = "temario.db"
EJEMPLOS_PATH = "ejemplos_clase.txt"
NUM_PREGUNTAS_POR_TANDA = int(os.getenv("NUM_PREGUNTAS", "5"))
MAX_REPASOS_POR_TANDA = 2
MAX_PREGUNTAS_POR_ARTICULO = 6
FALLBACK_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.5-flash",
]

# Límites máximos permitidos por Telegram Poll (modo quiz)
TELEGRAM_MAX_PREGUNTA = 300
TELEGRAM_MAX_OPCION = 100
TELEGRAM_MAX_OPCION_NUEVA = 95
TELEGRAM_MAX_EXPLICACION = 200

PATRONES_NORMAS: list[tuple[str, tuple[str, ...]]] = [
    ("constitucion", (r"\bconstituci[oó]n\b", r"\bce\b", r"\bcarta magna\b")),
    ("ley_7_1985", (r"\b7/1985\b", r"\blbrl\b", r"bases del r[eé]gimen local")),
    ("rd_2568", (r"\b2568/1986\b", r"\brof\b", r"reglamento de organizaci[oó]n,\s*funcionamiento")),
    ("trebep", (r"\btrebep\b", r"\b5/2015\b", r"estatuto b[aá]sico del empleado p[uú]blico")),
    ("convenio", (r"convenio colectivo", r"acuerdo regulador")),
    ("lo_3_2007", (r"\b3/2007\b", r"ley org[aá]nica\s*3/2007")),
    ("ley_12_2007", (r"\b12/2007\b", r"igualdad de g[eé]nero en andaluc[ií]a")),
    ("lo_1_2004", (r"\b1/2004\b", r"ley org[aá]nica\s*1/2004")),
    ("ley_13_2007", (r"\b13/2007\b", r"ley\s*13/2007")),
    ("ley_31_1995", (r"\b31/1995\b", r"\blprl\b", r"prevenci[oó]n de riesgos laborales")),
    ("maquinas_papel", (r"\breprograf[ií]a\b", r"\bfotocopiadora\b", r"\bplastificadora\b", r"\bencuadernadora\b", r"\bdestructora\b", r"\bguillotina\b", r"\bt[oó]ner\b", r"\bgramaje\b", r"\bdin\s*a4\b")),
    ("cargas", (r"manipulaci[oó]n manual de cargas", r"\b487/1997\b")),
    ("emergencias", (r"plan de autoprotecci[oó]n", r"plan de emergencia")),
]


def _norma_esperada_de_referencia(referencia: str) -> str | None:
    ref_low = referencia.lower()
    if "constitucion" in ref_low or "constitución" in ref_low:
        return "constitucion"
    if re.search(r"(?<!\d)7\s*[-/]\s*1985(?!\d)", ref_low):
        return "ley_7_1985"
    if "2568" in ref_low:
        return "rd_2568"
    if "trebep" in ref_low:
        return "trebep"
    if "convenio" in ref_low:
        return "convenio"
    if re.search(r"(?<!\d)13\s*[-/]\s*2007(?!\d)", ref_low):
        return "ley_13_2007"
    if re.search(r"(?<!\d)12\s*[-/]\s*2007(?!\d)", ref_low):
        return "ley_12_2007"
    if re.search(r"(?<!\d)3\s*[-/]\s*2007(?!\d)", ref_low):
        return "lo_3_2007"
    if re.search(r"(?<!\d)1\s*[-/]\s*2004(?!\d)", ref_low):
        return "lo_1_2004"
    if re.search(r"(?<!\d)31\s*[-/]\s*1995(?!\d)", ref_low):
        return "ley_31_1995"
    if "máquinas" in ref_low or "maquinas" in ref_low or "papel" in ref_low:
        return "maquinas_papel"
    if "cargas" in ref_low:
        return "cargas"
    if "emergencias" in ref_low:
        return "emergencias"
    return None


def detectar_normas_en_texto(texto: str) -> set[str]:
    encontradas: set[str] = set()
    for norma_id, patrones in PATRONES_NORMAS:
        for pat in patrones:
            if re.search(pat, texto, re.IGNORECASE):
                encontradas.add(norma_id)
                break
    return encontradas

MENSAJE_BIENVENIDA = (
    "👋 ¡Bienvenido/a a *OrdenanzaCordoba* (`@ordenayuncordoba_bot`), "
    "el bot de estudio creado por *Pako García*!\n\n"
    "✅ Tu suscripción está activa. Recibirás automáticamente:\n"
    "• *5 preguntas tipo test* en cada franja (*09:00, 14:00 y 20:00 h*).\n"
    "• El *💡 TIP DE HOY* cada noche a las 20:00 h.\n"
    "• Un *📊 Informe Semanal* y *🏆 Podio de la Liga* los domingos por la noche (con puntuación real `+1 / -0,25`, rachas y los artículos más fallados).\n\n"
    "🧭 *Comandos útiles:*\n"
    "• `/estadisticas` — Tu informe personal por temas.\n"
    "• `/ranking` — Clasificación provisional de la semana.\n"
    "• `/alias TuApodo` — Cambia tu nombre en el podio.\n"
    "• `/anonimo` — Ocultarte del podio público.\n"
    "• `/baja` — Pausar el envío de tests (`/start` para volver)."
)

MENSAJE_BAJA = (
    "🔕 Has pausado tu suscripción en *OrdenanzaCordoba*.\n"
    "No recibirás más tandas de preguntas. Cuando quieras volver a activarla, solo tienes que pulsar `/start`."
)


class PreguntaTest(BaseModel):
    pregunta: str = Field(
        description="Enunciado de la pregunta tipo test (máximo 280 caracteres)."
    )
    opciones: list[str] = Field(
        description="Lista de exactamente 4 opciones de respuesta (máximo 95 caracteres cada una), sin letras iniciales como a), b), etc."
    )
    indice_correcta: int = Field(
        description="Índice entero de 0 a 3 que señala cuál de las 4 opciones es la respuesta correcta."
    )
    explicacion: str = Field(
        description="Explicación jurídica concisa (máximo 190 caracteres) citando el artículo exacto."
    )


SYSTEM_INSTRUCTION = """Eres miembro de un Tribunal Calificador de oposiciones de ORDENANZA / SUBALTERNO del Ayuntamiento de Córdoba (Agrupación Profesional - sin titulación universitaria).
Tu misión es redactar preguntas tipo test CLARAS, DIRECTAS y AJUSTADAS AL NIVEL REAL DE ORDENANZA siguiendo estas reglas estrictas:

1. CONTEXTO OBLIGATORIO EN EL ENUNCIADO: Empieza SIEMPRE el enunciado situando claramente al opositor en la norma y el artículo (por ejemplo: «Según el art. 14 de la Constitución Española...», «Conforme al art. 8 de la Ley 7/1985 (LBRL)...», «Según el art. 5 del Convenio del Ayto. de Córdoba...»). NUNCA redactes preguntas genéricas o ambiguas sin decir a qué ley o materia se refieren.
2. NIVEL ORDENANZA (AGRUPACIÓN PROFESIONAL): Pregunta por las IDEAS PRINCIPALES y conceptos troncales del artículo (definiciones básicas, órganos principales, plazos clave, derechos fundamentales, competencias claras, quién aprueba o preside algo). Evita tecnicismos enrevesados o matices propios de Técnico Superior (A1/A2).
3. LITERALIDAD Y CLARIDAD: Básate estrictamente en el texto literal del artículo proporcionado, redactando con lenguaje administrativo claro, directo y fácil de leer en un teléfono móvil.
4. OPCIONES CLARAS Y CONCISAS:
   - Diseña 4 opciones breves, concretas y de longitud parecida (preferiblemente entre 30 y 75 caracteres cada una; nunca más de 95).
   - Los 3 distractores deben ser plausibles pero claramente distinguibles para quien haya estudiado el artículo (cambiando un órgano, un plazo o un concepto clave, sin retorcer la gramática).
   - No incluyas prefijos como «a)», «b)», «1.» ni uses «Todas las anteriores son correctas».
5. LÍMITES ESTRICTOS DE LONGITUD:
   - pregunta: máximo 280 caracteres.
   - opciones: exactamente 4 textos de máximo 95 caracteres cada uno.
   - indice_correcta: entero entre 0 y 3.
   - explicacion: máximo 190 caracteres, citando siempre la norma y el artículo exacto. NUNCA menciones letras de opción («La opción A...») porque las opciones se barajarán después.
"""


# ============================================================================
# FUNCIONES DE SEGURIDAD, CIFRADO DE DATOS PERSONALES Y SANEAMIENTO
# ============================================================================

def _obtener_fernet(secret_seed: str | None = None) -> Fernet | None:
    """Deriva una clave simétrica AES-128 (Fernet) a partir del token secreto en entorno."""
    semilla = secret_seed or os.getenv("TELEGRAM_BOT_TOKEN") or ""
    if not semilla or semilla == "tu_bot_token_de_telegram_aqui":
        return None
    digest = hashlib.sha256(semilla.encode("utf-8")).digest()
    key = base64.urlsafe_b64encode(digest)
    return Fernet(key)


def sanitizar_nombre_usuario(nombre: str) -> str:
    """Limpia caracteres de control y escapa caracteres especiales de Markdown para prevenir inyección."""
    if not nombre:
        return "Opositor/a"
    limpio = re.sub(r"[\r\n\t\x00-\x1f\x7f]", " ", str(nombre)).strip()
    limpio = re.sub(r"[*_`\[\]()~>#+=|{}!]", "", limpio)
    limpio = re.sub(r"\s+", " ", limpio).strip()
    return (limpio[:60] if limpio else "Opositor/a")


def cifrar_nombre(nombre_plano: str, bot_token: str | None = None) -> str:
    """Cifra el nombre del usuario con AES/Fernet antes de guardarlo en SQLite."""
    nombre_limpio = sanitizar_nombre_usuario(nombre_plano)
    if nombre_limpio.startswith("ENC:"):
        return nombre_limpio
    f = _obtener_fernet(bot_token)
    if not f:
        return nombre_limpio
    token_cifrado = f.encrypt(nombre_limpio.encode("utf-8")).decode("utf-8")
    return f"ENC:{token_cifrado}"


def descifrar_nombre(valor_guardado: str, bot_token: str | None = None) -> str:
    """Descifra en memoria el nombre del usuario almacenado en SQLite."""
    if not valor_guardado:
        return "Opositor/a"
    if not str(valor_guardado).startswith("ENC:"):
        return sanitizar_nombre_usuario(valor_guardado)
    f = _obtener_fernet(bot_token)
    if not f:
        return "Suscriptor Protegido"
    try:
        datos = f.decrypt(valor_guardado[4:].encode("utf-8")).decode("utf-8")
        return sanitizar_nombre_usuario(datos)
    except (InvalidToken, Exception):
        return "Suscriptor Protegido"


def enmascarar_id(chat_id: str) -> str:
    """Enmascara el chat_id para no exponer identificadores completos en los logs públicos de CI."""
    s = str(chat_id).strip()
    if len(s) <= 4:
        return "****"
    return f"***{s[-4:]}"


def validar_chat_id(chat_id: str) -> bool:
    """Valida que un chat_id de Telegram tenga formato seguro (entero con signo opcional o @canal)."""
    s = str(chat_id).strip()
    return bool(re.match(r"^(?:-?\d{5,20}|@[A-Za-z0-9_]{5,64})$", s))


# ============================================================================
# GESTIÓN DE BASE DE DATOS Y SUSCRIPTORES
# ============================================================================

def inicializar_tablas_auxiliares(db_path: str = DB_PATH) -> None:
    """Asegura que existan todas las tablas y columnas necesarias con controles de seguridad."""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        columnas_frag = {
            info[1] for info in cursor.execute("PRAGMA table_info(fragmentos)").fetchall()
        }
        if columnas_frag and "fallos_pendientes" not in columnas_frag:
            cursor.execute(
                "ALTER TABLE fragmentos ADD COLUMN fallos_pendientes INTEGER DEFAULT 0"
            )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS suscriptores (
                chat_id TEXT PRIMARY KEY,
                nombre TEXT,
                fecha_alta TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                activo INTEGER DEFAULT 1,
                alias TEXT,
                en_ranking INTEGER DEFAULT 1
            )
            """
        )
        columnas_susc = {
            info[1] for info in cursor.execute("PRAGMA table_info(suscriptores)").fetchall()
        }
        if "activo" not in columnas_susc:
            cursor.execute(
                "ALTER TABLE suscriptores ADD COLUMN activo INTEGER DEFAULT 1"
            )
        if "alias" not in columnas_susc:
            cursor.execute(
                "ALTER TABLE suscriptores ADD COLUMN alias TEXT"
            )
        if "en_ranking" not in columnas_susc:
            cursor.execute(
                "ALTER TABLE suscriptores ADD COLUMN en_ranking INTEGER DEFAULT 1"
            )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS tips_enviados (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fragmento_id INTEGER,
                referencia TEXT,
                tip TEXT,
                fecha TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS tandas_enviadas (
                clave_tanda TEXT PRIMARY KEY,
                fecha TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS encuestas_enviadas (
                poll_id TEXT PRIMARY KEY,
                chat_id TEXT,
                fragmento_id INTEGER,
                tema TEXT,
                referencia TEXT,
                indice_correcta INTEGER,
                fecha_envio TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                pregunta_id INTEGER
            )
            """
        )
        columnas_enc = {
            info[1] for info in cursor.execute("PRAGMA table_info(encuestas_enviadas)").fetchall()
        }
        if "pregunta_id" not in columnas_enc:
            cursor.execute(
                "ALTER TABLE encuestas_enviadas ADD COLUMN pregunta_id INTEGER"
            )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS fallos_usuario (
                chat_id TEXT,
                fragmento_id INTEGER,
                pendiente INTEGER DEFAULT 1,
                ultima_actualizacion TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (chat_id, fragmento_id)
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS banco_preguntas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fragmento_id INTEGER,
                modalidad TEXT,
                pregunta TEXT,
                opciones_json TEXT,
                indice_correcta INTEGER,
                explicacion TEXT,
                fecha_creacion TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS respuestas_usuarios (
                poll_id TEXT,
                chat_id TEXT,
                fragmento_id INTEGER,
                tema TEXT,
                referencia TEXT,
                opcion_elegida INTEGER,
                indice_correcta INTEGER,
                acertada INTEGER,
                fecha_respuesta TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (poll_id, chat_id)
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS estado_bot (
                clave TEXT PRIMARY KEY,
                valor TEXT
            )
            """
        )

        # Purga automática de metadatos de encuestas de más de 60 días (minimización de datos)
        cursor.execute(
            "DELETE FROM encuestas_enviadas WHERE fecha_envio < datetime('now', '-60 days')"
        )
        conn.commit()


def migrar_nombres_a_cifrado(bot_token: str | None = None, db_path: str = DB_PATH) -> int:
    """Cifra cualquier nombre o alias en texto plano existente en la tabla `suscriptores`."""
    f = _obtener_fernet(bot_token)
    if not f:
        return 0
    migrados = 0
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT chat_id, nombre, alias FROM suscriptores")
        for cid, nombre, alias in cursor.fetchall():
            if nombre and not str(nombre).startswith("ENC:"):
                cifrado = cifrar_nombre(nombre, bot_token)
                cursor.execute(
                    "UPDATE suscriptores SET nombre = ? WHERE chat_id = ?",
                    (cifrado, cid),
                )
                migrados += 1
            if alias and not str(alias).startswith("ENC:"):
                alias_cif = cifrar_nombre(alias, bot_token)
                cursor.execute(
                    "UPDATE suscriptores SET alias = ? WHERE chat_id = ?",
                    (alias_cif, cid),
                )
                migrados += 1
        conn.commit()
    return migrados


def nombre_publico_seguro(nombre_plano: str, alias_plano: str | None = None) -> str:
    """
    Devuelve el alias elegido o un nombre corto seguro (PrimerNombre Inicial.)
    para mostrar en el podio público sin exponer apellidos completos (RGPD).
    """
    if alias_plano and alias_plano.strip():
        return sanitizar_nombre_usuario(alias_plano)[:20]
    limpio = sanitizar_nombre_usuario(nombre_plano)
    if limpio in ("Administrador", "Pako García"):
        return "Pako G."
    partes = limpio.split()
    if len(partes) >= 2:
        return f"{partes[0][:15]} {partes[1][0].upper()}."
    return limpio[:18]


def desactivar_suscriptor(chat_id: str, db_path: str = DB_PATH) -> None:
    """Marca un suscriptor como inactivo (activo = 0) cuando solicita /baja o bloquea el bot."""
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE suscriptores SET activo = 0 WHERE chat_id = ?",
            (str(chat_id).strip(),),
        )
        conn.commit()


def purgar_usuarios_inactivos(db_path: str = DB_PATH) -> int:
    """
    Limpieza dominical RGPD: elimina por completo de todas las tablas de la base de datos
    (respuestas_usuarios, encuestas_enviadas, fallos_usuario y suscriptores) cualquier rastro
    de los usuarios que hayan bloqueado el bot o solicitado la baja (activo = 0).
    """
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT chat_id FROM suscriptores WHERE COALESCE(activo, 1) = 0"
        )
        inactivos = [fila[0] for fila in cursor.fetchall()]

        if not inactivos:
            return 0

        placeholders = ",".join("?" for _ in inactivos)
        cursor.execute(
            f"DELETE FROM respuestas_usuarios WHERE chat_id IN ({placeholders})",
            inactivos,
        )
        cursor.execute(
            f"DELETE FROM encuestas_enviadas WHERE chat_id IN ({placeholders})",
            inactivos,
        )
        cursor.execute(
            f"DELETE FROM fallos_usuario WHERE chat_id IN ({placeholders})",
            inactivos,
        )
        cursor.execute(
            f"DELETE FROM suscriptores WHERE chat_id IN ({placeholders})",
            inactivos,
        )
        conn.commit()
        return len(inactivos)


def extraer_tema_de_referencia(referencia: str) -> str:
    """Extrae el nombre del tema a partir de la referencia ('Tema1 - Constitucion | Artículo 14')."""
    if " | " in referencia:
        return referencia.split(" | ", 1)[0].strip()
    return "Temario General"


def formatear_contexto_normativo(referencia: str) -> str:
    """Convierte una referencia interna ('Tema2 - Ley - 7 - 1985 | Artículo 8') en nombre jurídico claro."""
    tema = extraer_tema_de_referencia(referencia)
    articulo = referencia.split(" | ", 1)[1].strip() if " | " in referencia else referencia
    t_low = tema.lower()
    if "constitucion" in t_low or "constitución" in t_low:
        norma = "la Constitución Española"
    elif re.search(r"(?<!\d)7\s*[-/]\s*1985(?!\d)", t_low):
        norma = "la Ley 7/1985 de Bases del Régimen Local (LBRL)"
    elif "2568" in t_low:
        norma = "el RD 2568/1986 (ROF)"
    elif "trebep" in t_low:
        norma = "el TREBEP (Estatuto Básico del Empleado Público)"
    elif "convenio" in t_low:
        norma = "el Convenio Colectivo del Ayuntamiento de Córdoba"
    elif re.search(r"(?<!\d)13\s*[-/]\s*2007(?!\d)", t_low):
        norma = "la Ley 13/2007 de Protección contra la Violencia de Género en Andalucía"
    elif re.search(r"(?<!\d)12\s*[-/]\s*2007(?!\d)", t_low):
        norma = "la Ley 12/2007 de Igualdad de Andalucía"
    elif re.search(r"(?<!\d)3\s*[-/]\s*2007(?!\d)", t_low):
        norma = "la Ley Orgánica 3/2007 de Igualdad"
    elif re.search(r"(?<!\d)1\s*[-/]\s*2004(?!\d)", t_low):
        norma = "la Ley Orgánica 1/2004 contra la Violencia de Género"
    elif re.search(r"(?<!\d)31\s*[-/]\s*1995(?!\d)", t_low):
        norma = "la Ley 31/1995 de Prevención de Riesgos Laborales (LPRL)"
    elif "cargas" in t_low:
        norma = "el RD 487/1997 sobre Manipulación Manual de Cargas"
    elif "emergencias" in t_low:
        norma = "el Plan de Emergencias y Autoprotección del Ayuntamiento de Córdoba"
    else:
        norma = tema
    return f"{articulo} de {norma}"


def obtener_clave_tanda_actual() -> str:
    """Devuelve un identificador único del día y franja actual (ej. '2026-11-16_MEDIODIA')."""
    ahora = datetime.now(timezone.utc)
    fecha_str = ahora.strftime("%Y-%m-%d")
    if ahora.hour < 11:
        franja = "MANANA"
    elif ahora.hour < 16:
        franja = "MEDIODIA"
    else:
        franja = "NOCHE"
    return f"{fecha_str}_{franja}"


def tanda_ya_enviada(clave_tanda: str, db_path: str = DB_PATH) -> bool:
    """Comprueba si la tanda programada de esta franja ya se envió hoy."""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT 1 FROM tandas_enviadas WHERE clave_tanda = ?",
            (clave_tanda,),
        )
        return cursor.fetchone() is not None


def registrar_tanda_enviada(clave_tanda: str, db_path: str = DB_PATH) -> None:
    """Registra la tanda actual como enviada para evitar duplicados."""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT OR IGNORE INTO tandas_enviadas (clave_tanda) VALUES (?)",
            (clave_tanda,),
        )
        conn.commit()


def enviar_mensaje_telegram(
    bot_token: str,
    channel_id: str,
    texto: str,
) -> bool:
    """Envía un mensaje de texto a Telegram. Si el usuario bloqueó el bot (403), lo desactiva."""
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    resp = requests.post(
        url,
        json={
            "chat_id": channel_id,
            "text": texto,
            "parse_mode": "Markdown",
        },
        timeout=20,
    )
    if resp.status_code == 403:
        desactivar_suscriptor(channel_id)
        return False
    if not resp.ok:
        resp2 = requests.post(
            url,
            json={
                "chat_id": channel_id,
                "text": texto,
            },
            timeout=20,
        )
        if resp2.status_code == 403:
            desactivar_suscriptor(channel_id)
            return False
        return resp2.ok
    return True


def construir_informe_semanal_usuario(
    chat_id: str,
    nombre_plano: str,
    dias: int = 7,
    db_path: str = DB_PATH,
) -> str | None:
    """
    Construye el Informe Semanal de rendimiento de un suscriptor:
    - Total respondidas, aciertos, fallos y % de acierto.
    - Desglose por cada Tema ordenado de peor a mejor resultado.
    - Artículos concretos fallados que debe repasar (y que el bot volverá a preguntar).
    """
    nombre_seguro = sanitizar_nombre_usuario(nombre_plano)
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT COUNT(*), SUM(acertada)
            FROM respuestas_usuarios
            WHERE chat_id = ?
              AND fecha_respuesta >= datetime('now', ?)
            """,
            (str(chat_id), f"-{dias} days"),
        )
        fila_tot = cursor.fetchone()
        total_resp = fila_tot[0] or 0
        aciertos = fila_tot[1] or 0

        if total_resp == 0:
            return None

        fallos = total_resp - aciertos
        pct_global = round((aciertos / total_resp) * 100, 1)

        cursor.execute(
            """
            SELECT tema, COUNT(*) AS tot, SUM(acertada) AS ok
            FROM respuestas_usuarios
            WHERE chat_id = ?
              AND fecha_respuesta >= datetime('now', ?)
            GROUP BY tema
            ORDER BY (CAST(SUM(acertada) AS REAL) / COUNT(*)) ASC, tot DESC
            """,
            (str(chat_id), f"-{dias} days"),
        )
        por_tema = cursor.fetchall()

        cursor.execute(
            """
            SELECT DISTINCT referencia
            FROM respuestas_usuarios
            WHERE chat_id = ?
              AND acertada = 0
              AND fecha_respuesta >= datetime('now', ?)
            ORDER BY fecha_respuesta DESC
            LIMIT 12
            """,
            (str(chat_id), f"-{dias} days"),
        )
        refs_falladas = [r[0] for r in cursor.fetchall()]

    lineas = [
        f"📊 *INFORME SEMANAL DE ESTUDIO — {nombre_seguro}*",
        "━━━━━━━━━━━━━━━━━━━━━━",
        f"🎯 *Respondidas:* {total_resp} | ✅ *Aciertos:* {aciertos} | ❌ *Fallos:* {fallos} (*{pct_global}%*)",
        "",
        "📚 *Rendimiento por Temas (de mayor a menor prioridad de repaso):*",
    ]

    tema_mas_flojo = None
    for idx, (tema, tot, ok) in enumerate(por_tema):
        ok = ok or 0
        pct = round((ok / tot) * 100, 1)
        if idx == 0 and pct < 80:
            tema_mas_flojo = tema
        if pct >= 80:
            icono = "🟢"
        elif pct >= 60:
            icono = "🟡"
        else:
            icono = "🔴"
        lineas.append(f"  {icono} *{tema}:* {ok}/{tot} aciertos (*{pct}%*)")

    if tema_mas_flojo:
        lineas.append(f"\n🔎 *Tema que más necesitas reforzar:* _{tema_mas_flojo}_")

    if refs_falladas:
        lineas.append("\n⚠️ *Artículos fallados esta semana (marcados para volver a preguntarse):*")
        for ref in refs_falladas:
            lineas.append(f"  • {ref}")
    else:
        lineas.append("\n🏆 *¡Enhorabuena! No has fallado ningún artículo esta semana.*")

    lineas.append(
        "\n🔄 _Los artículos fallados quedan priorizados en la base de datos para volver a salir en próximas tandas hasta su total asimilación._"
    )
    return "\n".join(lineas)


def construir_podio_semanal(
    bot_token: str | None = None,
    chat_id_solicitante: str | None = None,
    dias: int = 7,
    db_path: str = DB_PATH,
) -> str | None:
    """
    Genera la clasificación semanal de la Liga de Ordenanzas (puntuación oficial:
    +1,00 punto por acierto y -0,25 puntos por fallo), medallas de constancia/precisión
    y el Top 3 de artículos más fallados por el grupo en los últimos 7 días.
    """
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT s.chat_id,
                   s.nombre,
                   s.alias,
                   COALESCE(s.en_ranking, 1) AS en_ranking,
                   COUNT(r.poll_id) AS total_resp,
                   COALESCE(SUM(r.acertada), 0) AS aciertos,
                   COUNT(DISTINCT DATE(r.fecha_respuesta)) AS dias_activos
            FROM suscriptores s
            JOIN respuestas_usuarios r ON r.chat_id = s.chat_id
            WHERE COALESCE(s.activo, 1) = 1
              AND r.fecha_respuesta >= datetime('now', ?)
            GROUP BY s.chat_id
            HAVING total_resp > 0
            """,
            (f"-{dias} days",),
        )
        filas_users = cursor.fetchall()

        cursor.execute(
            """
            SELECT referencia,
                   COUNT(*) AS intentos,
                   SUM(CASE WHEN acertada = 0 THEN 1 ELSE 0 END) AS fallos
            FROM respuestas_usuarios
            WHERE fecha_respuesta >= datetime('now', ?)
            GROUP BY referencia
            HAVING intentos >= 3 AND fallos > 0
            ORDER BY (CAST(fallos AS REAL) / intentos) DESC, fallos DESC
            LIMIT 3
            """,
            (f"-{dias} days",),
        )
        top_trampas = cursor.fetchall()

    if not filas_users:
        return None

    clasificacion = []
    for cid, nom_cif, alias_cif, en_ranking, tot, ok, dias_act in filas_users:
        fallos = tot - ok
        puntos = round(ok - (0.25 * fallos), 2)
        pct = round((ok / tot) * 100, 1) if tot > 0 else 0.0
        nom_plano = descifrar_nombre(nom_cif, bot_token)
        alias_plano = descifrar_nombre(alias_cif, bot_token) if alias_cif else None
        etiqueta_pub = nombre_publico_seguro(nom_plano, alias_plano)

        medallas = []
        if tot >= 10 and pct >= 85.0:
            medallas.append("🎯")
        if dias_act >= 5:
            medallas.append("🔥")

        clasificacion.append(
            {
                "chat_id": str(cid),
                "nombre_pub": etiqueta_pub,
                "en_ranking": int(en_ranking),
                "puntos": puntos,
                "aciertos": ok,
                "fallos": fallos,
                "pct": pct,
                "dias": dias_act,
                "medallas": "".join(medallas),
            }
        )

    clasificacion.sort(key=lambda x: (-x["puntos"], -x["aciertos"], -x["pct"]))

    visibles = [c for c in clasificacion if c["en_ranking"] == 1]
    iconos_puesto = ["🥇", "🥈", "🥉"]

    lineas = [
        "🏆 *LIGA SEMANAL — OPOSICIONES ORDENANZA CÓRDOBA*",
        "_Puntuación oficial de examen: +1,00 acierto | -0,25 fallo_",
        "━━━━━━━━━━━━━━━━━━━━━━",
    ]

    if visibles:
        for idx, item in enumerate(visibles[:10]):
            pos = iconos_puesto[idx] if idx < 3 else f"*{idx + 1}.º*"
            med = f" {item['medallas']}" if item["medallas"] else ""
            pts_str = f"{item['puntos']:.2f}".replace(".", ",")
            lineas.append(
                f"{pos} *{item['nombre_pub']}*{med} — `{pts_str} pts` "
                f"({item['aciertos']}✅ / {item['fallos']}❌ · {item['dias']}d🔥)"
            )
    else:
        lineas.append("_Todos los participantes están en modo discreto esta semana._")

    if chat_id_solicitante:
        for idx, item in enumerate(clasificacion, start=1):
            if item["chat_id"] == str(chat_id_solicitante):
                pts_str = f"{item['puntos']:.2f}".replace(".", ",")
                lineas.append(
                    f"\n📍 *Tu posición actual:* {idx}.º de {len(clasificacion)} (`{pts_str} pts` · {item['pct']}%)"
                )
                break

    if top_trampas:
        lineas.append("\n💀 *TOP 3 ARTÍCULOS TRAMPA DE LA SEMANA (Grupo):*")
        for idx, (ref, intentos, fallos) in enumerate(top_trampas, start=1):
            pct_fallo = round((fallos / intentos) * 100)
            lineas.append(f"  {idx}. {ref} — *{pct_fallo}% de fallos*")

    lineas.append(
        "\n🎖️ _Insignias: 🎯 Francotirador (≥85%) · 🔥 Constancia (≥5 días)_\n"
        "💡 _Usa `/alias TuApodo` para personalizar tu nombre o `/anonimo` para ocultarte._"
    )
    return "\n".join(lineas)


def sincronizar_suscriptores(
    bot_token: str,
    channel_id_principal: str | None,
    db_path: str = DB_PATH,
) -> list[str]:
    """
    Lee `getUpdates` de Telegram con controles de seguridad:
    1. Cifra nombres personales en SQLite con AES/Fernet.
    2. Gestiona altas (/start) y bajas voluntarias (/baja, /stop) o bloqueos del bot.
    3. Procesa `poll_answer` validando rangos y actualizando `fallos_pendientes`.
    """
    inicializar_tablas_auxiliares(db_path)
    migrar_nombres_a_cifrado(bot_token, db_path)

    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        if (
            channel_id_principal
            and channel_id_principal != "@tu_canal_o_id_numerico_aqui"
            and validar_chat_id(channel_id_principal)
        ):
            cid_admin = str(channel_id_principal).strip()
            cursor.execute(
                "INSERT OR IGNORE INTO suscriptores (chat_id, nombre, activo) VALUES (?, ?, 1)",
                (cid_admin, cifrar_nombre("Pako García", bot_token)),
            )

        cursor.execute("SELECT chat_id, nombre, COALESCE(activo, 1) FROM suscriptores")
        existentes = {
            fila[0]: (descifrar_nombre(fila[1], bot_token), int(fila[2]))
            for fila in cursor.fetchall()
        }

        cursor.execute("SELECT valor FROM estado_bot WHERE clave = 'ultimo_update_id'")
        fila_offset = cursor.fetchone()
        offset = int(fila_offset[0]) + 1 if fila_offset else None

        max_update_id = None
        solicitudes_estadisticas = set()
        solicitudes_ranking = set()

        try:
            url_updates = f"https://api.telegram.org/bot{bot_token}/getUpdates"
            while True:
                params = {"timeout": 2, "limit": 100}
                if offset is not None:
                    params["offset"] = offset
                resp = requests.get(url_updates, params=params, timeout=15)
                datos = resp.json()
                if not (resp.ok and datos.get("ok")):
                    break
                lote = datos.get("result", [])
                if not lote:
                    break

                for upd in lote:
                    uid = upd.get("update_id")
                    if uid is not None:
                        max_update_id = uid if max_update_id is None else max(max_update_id, uid)
                        offset = max_update_id + 1

                    # A) Procesar cambios de estado de bloqueo del bot (my_chat_member)
                    chat_member = upd.get("my_chat_member")
                    if chat_member:
                        cm_chat = chat_member.get("chat", {})
                        cm_cid = str(cm_chat.get("id", "")).strip()
                        nuevo_estado = chat_member.get("new_chat_member", {}).get("status", "")
                        if validar_chat_id(cm_cid) and nuevo_estado in ("kicked", "left"):
                            cursor.execute(
                                "UPDATE suscriptores SET activo = 0 WHERE chat_id = ?",
                                (cm_cid,),
                            )
                            if cm_cid in existentes:
                                existentes[cm_cid] = (existentes[cm_cid][0], 0)

                    # B) Procesar mensajes de texto (/start, /baja, /estadisticas, /ranking, /alias, /anonimo)
                    msg = upd.get("message") or {}
                    chat = msg.get("chat", {})
                    cid = str(chat.get("id", "")).strip()
                    texto_original = (msg.get("text") or "").strip()
                    texto_msg = texto_original.lower()
                    if cid and validar_chat_id(cid):
                        nombre_plano = sanitizar_nombre_usuario(
                            f"{chat.get('first_name', '')} {chat.get('last_name', '')}".strip()
                            or chat.get("title")
                            or chat.get("username")
                            or "Opositor/a"
                        )
                        nombre_cif = cifrar_nombre(nombre_plano, bot_token)

                        if texto_msg in ("/baja", "/stop", "/pausa"):
                            cursor.execute(
                                "UPDATE suscriptores SET activo = 0 WHERE chat_id = ?",
                                (cid,),
                            )
                            if cid in existentes:
                                existentes[cid] = (existentes[cid][0], 0)
                            enviar_mensaje_telegram(bot_token, cid, MENSAJE_BAJA)
                            continue

                        if cid not in existentes:
                            cursor.execute(
                                "INSERT OR IGNORE INTO suscriptores (chat_id, nombre, activo, en_ranking) VALUES (?, ?, 1, 1)",
                                (cid, nombre_cif),
                            )
                            existentes[cid] = (nombre_plano, 1)
                            enviar_mensaje_telegram(bot_token, cid, MENSAJE_BIENVENIDA)
                        else:
                            if existentes[cid][1] == 0 and texto_msg in ("/start", "/alta"):
                                cursor.execute(
                                    "UPDATE suscriptores SET activo = 1, nombre = ? WHERE chat_id = ?",
                                    (nombre_cif, cid),
                                )
                                existentes[cid] = (nombre_plano, 1)
                                enviar_mensaje_telegram(bot_token, cid, MENSAJE_BIENVENIDA)
                            elif nombre_plano != "Opositor/a" and existentes[cid][0] in (
                                "Administrador",
                                "Opositor/a",
                            ):
                                cursor.execute(
                                    "UPDATE suscriptores SET nombre = ? WHERE chat_id = ?",
                                    (nombre_cif, cid),
                                )
                                existentes[cid] = (nombre_plano, existentes[cid][1])

                        if texto_msg.startswith("/alias"):
                            nuevo_alias = sanitizar_nombre_usuario(texto_original[6:])[:20]
                            if len(nuevo_alias) >= 2:
                                cursor.execute(
                                    "UPDATE suscriptores SET alias = ?, en_ranking = 1 WHERE chat_id = ?",
                                    (cifrar_nombre(nuevo_alias, bot_token), cid),
                                )
                                enviar_mensaje_telegram(
                                    bot_token,
                                    cid,
                                    f"🏷️ Alias actualizado. En la Liga Semanal aparecerás como: *{nuevo_alias}*",
                                )
                            else:
                                enviar_mensaje_telegram(
                                    bot_token,
                                    cid,
                                    "ℹ️ Escribe el apodo detrás del comando. Ejemplo: `/alias HalconCordobes`",
                                )
                        elif texto_msg in ("/anonimo", "/anónimo"):
                            cursor.execute(
                                "UPDATE suscriptores SET en_ranking = 0 WHERE chat_id = ?",
                                (cid,),
                            )
                            enviar_mensaje_telegram(
                                bot_token,
                                cid,
                                "🕵️ Modo discreto activado: tu nombre no saldrá en el podio público, pero seguirás recibiendo tu Informe Semanal privado. Puedes volver con `/visible`.",
                            )
                        elif texto_msg == "/visible":
                            cursor.execute(
                                "UPDATE suscriptores SET en_ranking = 1 WHERE chat_id = ?",
                                (cid,),
                            )
                            enviar_mensaje_telegram(
                                bot_token,
                                cid,
                                "🏆 ¡Genial! Vuelves a participar de forma visible en el podio de la Liga Semanal.",
                            )

                        if texto_msg.startswith(("/estadistica", "/estadística", "/informe")):
                            solicitudes_estadisticas.add(cid)
                        if texto_msg.startswith(("/ranking", "/podio", "/liga")):
                            solicitudes_ranking.add(cid)

                    # C) Procesar respuestas a encuestas (poll_answer)
                    poll_ans = upd.get("poll_answer")
                    if poll_ans:
                        poll_id = str(poll_ans.get("poll_id", "")).strip()
                        user_obj = poll_ans.get("user", {})
                        user_id = str(user_obj.get("id", "")).strip()
                        option_ids = poll_ans.get("option_ids", [])

                        if user_id and validar_chat_id(user_id) and user_id not in existentes:
                            nombre_u = sanitizar_nombre_usuario(
                                f"{user_obj.get('first_name', '')} {user_obj.get('last_name', '')}".strip()
                                or user_obj.get("username")
                                or "Opositor/a"
                            )
                            cursor.execute(
                                "INSERT OR IGNORE INTO suscriptores (chat_id, nombre, activo) VALUES (?, ?, 1)",
                                (user_id, cifrar_nombre(nombre_u, bot_token)),
                            )
                            existentes[user_id] = (nombre_u, 1)

                        if (
                            re.match(r"^\d{5,30}$", poll_id)
                            and validar_chat_id(user_id)
                            and option_ids
                            and isinstance(option_ids[0], int)
                            and 0 <= option_ids[0] <= 3
                        ):
                            opcion_elegida = int(option_ids[0])
                            cursor.execute(
                                """
                                SELECT fragmento_id, tema, referencia, indice_correcta
                                FROM encuestas_enviadas
                                WHERE poll_id = ?
                                """,
                                (poll_id,),
                            )
                            enc = cursor.fetchone()
                            if enc:
                                frag_id, tema, referencia, indice_correcta = enc
                                acertada = 1 if opcion_elegida == indice_correcta else 0

                                cursor.execute(
                                    "SELECT 1 FROM respuestas_usuarios WHERE poll_id = ? AND chat_id = ?",
                                    (poll_id, user_id),
                                )
                                if not cursor.fetchone():
                                    cursor.execute(
                                        """
                                        INSERT INTO respuestas_usuarios
                                        (poll_id, chat_id, fragmento_id, tema, referencia, opcion_elegida, indice_correcta, acertada)
                                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                                        """,
                                        (
                                            poll_id,
                                            user_id,
                                            frag_id,
                                            tema,
                                            referencia,
                                            opcion_elegida,
                                            indice_correcta,
                                            acertada,
                                        ),
                                    )
                                    if acertada == 0:
                                        cursor.execute(
                                            """
                                            INSERT INTO fallos_usuario (chat_id, fragmento_id, pendiente, ultima_actualizacion)
                                            VALUES (?, ?, 1, CURRENT_TIMESTAMP)
                                            ON CONFLICT(chat_id, fragmento_id) DO UPDATE SET
                                                pendiente = 1,
                                                ultima_actualizacion = CURRENT_TIMESTAMP
                                            """,
                                            (user_id, frag_id),
                                        )
                                    else:
                                        cursor.execute(
                                            """
                                            INSERT INTO fallos_usuario (chat_id, fragmento_id, pendiente, ultima_actualizacion)
                                            VALUES (?, ?, 0, CURRENT_TIMESTAMP)
                                            ON CONFLICT(chat_id, fragmento_id) DO UPDATE SET
                                                pendiente = 0,
                                                ultima_actualizacion = CURRENT_TIMESTAMP
                                            """,
                                            (user_id, frag_id),
                                        )

                if len(lote) < 100:
                    break

            if max_update_id is not None:
                cursor.execute(
                    "INSERT OR REPLACE INTO estado_bot (clave, valor) VALUES ('ultimo_update_id', ?)",
                    (str(max_update_id),),
                )
        except Exception as e:
            print(f"[Aviso] No se pudieron consultar novedades en getUpdates: {type(e).__name__}")

        conn.commit()

        for cid_est in solicitudes_estadisticas:
            nombre_u = existentes.get(cid_est, ("Opositor/a", 1))[0]
            informe = construir_informe_semanal_usuario(
                cid_est, nombre_u, dias=7, db_path=db_path
            )
            if informe:
                enviar_mensaje_telegram(bot_token, cid_est, informe)
            else:
                enviar_mensaje_telegram(
                    bot_token,
                    cid_est,
                    "📊 Aún no hay respuestas registradas en tus últimos 7 días. ¡Responde a las próximas tandas y verás aquí tu análisis por temas!",
                )

        for cid_rank in solicitudes_ranking:
            podio = construir_podio_semanal(
                bot_token=bot_token,
                chat_id_solicitante=cid_rank,
                dias=7,
                db_path=db_path,
            )
            if podio:
                enviar_mensaje_telegram(bot_token, cid_rank, podio)
            else:
                enviar_mensaje_telegram(
                    bot_token,
                    cid_rank,
                    "🏆 Aún no hay suficientes respuestas esta semana para mostrar la clasificación. ¡Responde a las próximas tandas para estrenar el podio!",
                )

        cursor.execute(
            "SELECT chat_id FROM suscriptores WHERE COALESCE(activo, 1) = 1 ORDER BY fecha_alta ASC"
        )
        return [fila[0] for fila in cursor.fetchall()]


def obtener_fragmentos_nuevos_tanda(
    cantidad: int = NUM_PREGUNTAS_POR_TANDA,
    db_path: str = DB_PATH,
    max_preguntas_articulo: int = MAX_PREGUNTAS_POR_ARTICULO,
) -> list[tuple[int, str, str, int]]:
    """
    Selecciona `cantidad` fragmentos nuevos para la tanda común priorizando los artículos
    con menos preguntas activas en `banco_preguntas` (y menor `veces_usado`), respetando el
    tope `max_preguntas_articulo` y evitando los preguntados en las últimas 48 horas.
    """
    if not os.path.exists(db_path):
        raise FileNotFoundError(
            f"No existe la base de datos '{db_path}'. Ejecuta primero 1_procesar_pdf.py."
        )

    seleccionados: list[tuple[int, str, str, int]] = []
    ids_usados: set[int] = set()

    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT fragmento_id
            FROM encuestas_enviadas
            WHERE fecha_envio >= datetime('now', '-2 days')
            GROUP BY fragmento_id
            """
        )
        recien_preguntados = {fila[0] for fila in cursor.fetchall() if fila[0] is not None}

        cursor.execute(
            """
            SELECT f.id, f.referencia, f.contenido, f.veces_usado,
                   COALESCE(bp.num_preguntas, 0) AS num_preguntas
            FROM fragmentos f
            LEFT JOIN (
                SELECT fragmento_id, COUNT(*) AS num_preguntas
                FROM banco_preguntas
                WHERE COALESCE(oculta, 0) = 0
                GROUP BY fragmento_id
            ) bp ON bp.fragmento_id = f.id
            ORDER BY num_preguntas ASC, f.veces_usado ASC, RANDOM()
            """
        )
        candidatos = cursor.fetchall()

        # 1ª pasada: ni recién preguntados en 48h ni por encima del tope por artículo
        for fid, ref, cont, veces, num_p in candidatos:
            if len(seleccionados) >= cantidad:
                break
            if fid not in ids_usados and fid not in recien_preguntados and num_p < max_preguntas_articulo:
                seleccionados.append((fid, ref, cont, veces))
                ids_usados.add(fid)

        # 2ª pasada: si faltan, relajar regla de 48h manteniendo el tope por artículo
        if len(seleccionados) < cantidad:
            for fid, ref, cont, veces, num_p in candidatos:
                if len(seleccionados) >= cantidad:
                    break
                if fid not in ids_usados and num_p < max_preguntas_articulo:
                    seleccionados.append((fid, ref, cont, veces))
                    ids_usados.add(fid)

        # 3ª pasada de respaldo: si todo el banco superara el tope, completar por menor num_preguntas
        if len(seleccionados) < cantidad:
            for fid, ref, cont, veces, _ in candidatos:
                if len(seleccionados) >= cantidad:
                    break
                if fid not in ids_usados:
                    seleccionados.append((fid, ref, cont, veces))
                    ids_usados.add(fid)

    if not seleccionados:
        raise ValueError(f"La tabla 'fragmentos' en '{db_path}' está vacía.")

    return seleccionados


def obtener_repasos_personales(
    chat_id: str,
    max_repasos: int = MAX_REPASOS_POR_TANDA,
    db_path: str = DB_PATH,
) -> list[tuple[int, str, str]]:
    """
    Obtiene hasta `max_repasos` artículos fallados pendientes exclusivamente por `chat_id`
    que no se hayan preguntado a ese usuario en las últimas 48 horas.
    """
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT fu.fragmento_id, f.referencia, f.contenido
            FROM fallos_usuario fu
            JOIN fragmentos f ON f.id = fu.fragmento_id
            WHERE fu.chat_id = ?
              AND fu.pendiente = 1
              AND fu.fragmento_id NOT IN (
                  SELECT fragmento_id
                  FROM encuestas_enviadas
                  WHERE chat_id = ?
                    AND fecha_envio >= datetime('now', '-2 days')
                    AND fragmento_id IS NOT NULL
              )
            ORDER BY fu.ultima_actualizacion ASC, RANDOM()
            LIMIT ?
            """,
            (str(chat_id), str(chat_id), max_repasos),
        )
        return cursor.fetchall()


def limpiar_fallo_personal_enviado(
    chat_id: str,
    fragmento_id: int,
    db_path: str = DB_PATH,
) -> None:
    """Marca como ya repasado (`pendiente = 0`) el fallo personal al enviarlo en la tanda."""
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            UPDATE fallos_usuario
            SET pendiente = 0, ultima_actualizacion = CURRENT_TIMESTAMP
            WHERE chat_id = ? AND fragmento_id = ?
            """,
            (str(chat_id), fragmento_id),
        )
        conn.commit()


def _tokens_similitud(texto: str) -> set[str]:
    """Extrae tokens alfanuméricos normalizados en minúsculas para similitud Jaccard."""
    t = re.sub(r"^(?:🔄\s*)?(?:\[Repaso\]\s*)?", "", texto).strip().lower()
    return set(re.findall(r"[a-záéíóúüñ0-9]+", t))


def _normalizar_enunciado_sin_norma(texto: str) -> str:
    """Elimina prefijos y la coletilla inicial de norma/artículo para comparar el núcleo del enunciado."""
    t = re.sub(r"^(?:🔄\s*)?(?:\[Repaso\]\s*)?(?:\[Caso práctico\]\s*)?", "", texto).strip()
    t = re.sub(
        r"^(?:seg[uú]n|conforme\s+a|de\s+acuerdo\s+con|de\s+conformidad\s+con)\s+el\s+(?:art[íi]culo|art\.?)\s+[^,]+,\s*",
        "",
        t,
        flags=re.IGNORECASE,
    )
    return t.strip()


def _opciones_normalizadas(opciones: list[str]) -> set[str]:
    """Normaliza opciones (minúsculas, sin puntuación final) independientemente de su orden."""
    return {re.sub(r"[\s.]+$", "", str(o).strip().lower()) for o in opciones if str(o).strip()}


def similitud_jaccard(texto_a: str, texto_b: str) -> float:
    """Calcula la similitud de Jaccard entre los tokens de dos textos."""
    ta = _tokens_similitud(texto_a)
    tb = _tokens_similitud(texto_b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def es_pregunta_casi_duplicada(
    preg_a: str,
    opcs_a: list[str],
    preg_b: str,
    opcs_b: list[str],
    umbral: float = 0.85,
) -> tuple[bool, float]:
    """
    Detecta casi-duplicados comparando tanto `enunciado + opciones` (sin orden) como
    el núcleo del enunciado sin la coletilla de norma, evitando rechazar preguntas con
    igual enunciado pero opciones distintas.
    """
    set_oa = _opciones_normalizadas(opcs_a)
    set_ob = _opciones_normalizadas(opcs_b)
    sim_opcs = (len(set_oa & set_ob) / len(set_oa | set_ob)) if (set_oa and set_ob) else 0.0

    comb_a = f"{preg_a} {' '.join(sorted(set_oa))}"
    comb_b = f"{preg_b} {' '.join(sorted(set_ob))}"
    sim_total = similitud_jaccard(comb_a, comb_b)
    if sim_total > umbral:
        return True, sim_total

    sim_nucleo = similitud_jaccard(
        _normalizar_enunciado_sin_norma(preg_a),
        _normalizar_enunciado_sin_norma(preg_b),
    )
    if sim_nucleo > umbral and sim_opcs >= 0.5:
        return True, sim_nucleo

    return False, max(sim_total, sim_nucleo)


def guardar_en_banco_preguntas(
    fragmento_id: int,
    modalidad: str,
    test: PreguntaTest,
    db_path: str = DB_PATH,
) -> int:
    """Guarda una pregunta generada en `banco_preguntas` evitando duplicados exactos y casi-duplicados."""
    preg_limpia = re.sub(r"^(?:🔄\s*)?(?:\[Repaso\]\s*)?", "", test.pregunta).strip()
    opcs_norm_nuevas = sorted(_opciones_normalizadas(test.opciones))

    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, opciones_json FROM banco_preguntas WHERE LOWER(TRIM(pregunta)) = LOWER(?)",
            (preg_limpia,),
        )
        for ex_id, ex_opc_json in cursor.fetchall():
            try:
                ex_opcs_norm = sorted(_opciones_normalizadas(json.loads(ex_opc_json)))
            except Exception:
                ex_opcs_norm = []
            if ex_opcs_norm == opcs_norm_nuevas:
                return int(ex_id)

        cursor.execute(
            "SELECT id, pregunta, opciones_json FROM banco_preguntas WHERE fragmento_id = ? AND COALESCE(oculta, 0) = 0",
            (fragmento_id,),
        )
        for ex_id, ex_preg, ex_opc_json in cursor.fetchall():
            try:
                ex_opcs = json.loads(ex_opc_json)
            except Exception:
                ex_opcs = []
            dup, sim = es_pregunta_casi_duplicada(preg_limpia, test.opciones, ex_preg, ex_opcs)
            if dup:
                print(
                    f"[Dedup Jaccard] Pregunta similar ({sim:.2f} > 0.85) a ID {ex_id} en fragmento {fragmento_id}; no se duplica."
                )
                return int(ex_id)

        cursor.execute(
            """
            INSERT INTO banco_preguntas
            (fragmento_id, modalidad, pregunta, opciones_json, indice_correcta, explicacion)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                fragmento_id,
                modalidad,
                preg_limpia,
                json.dumps(test.opciones, ensure_ascii=False),
                test.indice_correcta,
                test.explicacion,
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)


def buscar_pregunta_cacheada_no_vista(
    chat_id: str,
    fragmento_id: int,
    db_path: str = DB_PATH,
) -> tuple[int, PreguntaTest] | None:
    """
    Busca en `banco_preguntas` una pregunta ya generada sobre `fragmento_id` que
    `chat_id` aún no haya recibido, para reutilizarla a coste 0 €.
    """
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT bp.id, bp.pregunta, bp.opciones_json, bp.indice_correcta, bp.explicacion
            FROM banco_preguntas bp
            WHERE bp.fragmento_id = ?
              AND COALESCE(bp.oculta, 0) = 0
              AND bp.id NOT IN (
                  SELECT COALESCE(pregunta_id, -1)
                  FROM encuestas_enviadas
                  WHERE chat_id = ?
              )
            ORDER BY RANDOM()
            LIMIT 1
            """,
            (fragmento_id, str(chat_id)),
        )
        fila = cursor.fetchone()

    if not fila:
        return None

    pid, preg, opc_json, idx_corr, expl = fila
    try:
        test = PreguntaTest(
            pregunta=preg,
            opciones=json.loads(opc_json),
            indice_correcta=int(idx_corr),
            explicacion=expl,
        )
        if not obtener_errores_longitud(test):
            return int(pid), test
    except Exception:
        return None
    return None


def registrar_encuesta_enviada(
    poll_id: str,
    chat_id: str,
    fragmento_id: int,
    referencia: str,
    indice_correcta: int,
    pregunta_id: int | None = None,
    db_path: str = DB_PATH,
) -> None:
    """Guarda los metadatos de cada Poll enviado para cruzar `poll_answer` y evitar repetir preguntas."""
    if not poll_id:
        return
    tema = extraer_tema_de_referencia(referencia)
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT OR REPLACE INTO encuestas_enviadas
            (poll_id, chat_id, fragmento_id, tema, referencia, indice_correcta, pregunta_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(poll_id),
                str(chat_id),
                fragmento_id,
                tema,
                referencia,
                indice_correcta,
                pregunta_id,
            ),
        )
        conn.commit()


def leer_ejemplos_clase(ruta: str = EJEMPLOS_PATH) -> str:
    """Lee ejemplos_clase.txt si existe para usarlo como referencia de estilo."""
    if os.path.exists(ruta):
        with open(ruta, "r", encoding="utf-8") as f:
            contenido = f.read().strip()
        if contenido:
            return contenido
    return ""


def obtener_errores_longitud(test: PreguntaTest, max_opcion: int = TELEGRAM_MAX_OPCION) -> list[str]:
    """Comprueba que ningún campo supere los límites de Telegram (300/100/200 o 95 en nuevas)."""
    errores = []
    if len(test.pregunta) > TELEGRAM_MAX_PREGUNTA:
        errores.append(
            f"- 'pregunta' tiene {len(test.pregunta)} caracteres (máximo permitido: {TELEGRAM_MAX_PREGUNTA}, objetivo: <= 280)."
        )
    if len(test.opciones) != 4:
        errores.append(
            f"- 'opciones' tiene {len(test.opciones)} elementos (debe tener exactamente 4)."
        )
    for idx, opcion in enumerate(test.opciones):
        if len(opcion) > max_opcion:
            errores.append(
                f"- 'opciones[{idx}]' tiene {len(opcion)} caracteres (máximo permitido: {max_opcion})."
            )
    if not (0 <= test.indice_correcta <= 3):
        errores.append(
            f"- 'indice_correcta' es {test.indice_correcta} (debe estar entre 0 y 3)."
        )
    if len(test.explicacion) > TELEGRAM_MAX_EXPLICACION:
        errores.append(
            f"- 'explicacion' tiene {len(test.explicacion)} caracteres (máximo permitido: {TELEGRAM_MAX_EXPLICACION}, objetivo: <= 190)."
        )
    return errores


def validar_pregunta_post_generacion(test: PreguntaTest, referencia: str) -> list[str]:
    """
    Valida antes de guardar en `banco_preguntas`:
    1. Longitudes estrictas (pregunta <= 300, opciones <= 95, explicacion <= 200).
    2. Coherencia de norma: que no cite otra norma conocida distinta a `referencia`.
    3. Coherencia de artículo: si `referencia` indica Artículo N y el enunciado cita otro Artículo M sin citar N.
    """
    errores = obtener_errores_longitud(test, max_opcion=TELEGRAM_MAX_OPCION_NUEVA)

    norma_esperada = _norma_esperada_de_referencia(referencia)
    texto_enunciado = test.pregunta
    texto_completo = f"{test.pregunta} {test.explicacion}"
    normas_citadas = detectar_normas_en_texto(texto_completo)
    if norma_esperada and normas_citadas:
        ajenas = normas_citadas - {norma_esperada}
        if ajenas and norma_esperada not in normas_citadas:
            errores.append(
                f"- Norma citada ({', '.join(sorted(ajenas))}) difiere de la referencia '{referencia}' ({norma_esperada})."
            )

    m_ref_art = re.search(r"art[íi]culo\s+(\d+(?:\s+(?:bis|ter|quater))?)", referencia, re.IGNORECASE)
    if m_ref_art:
        art_esp = re.sub(r"\s+", " ", m_ref_art.group(1).lower())
        arts_citados = {
            re.sub(r"\s+", " ", a.lower())
            for a in re.findall(r"(?:art[íi]culo|art\.?)\s+(\d+(?:\s+(?:bis|ter|quater))?)", texto_enunciado, re.IGNORECASE)
        }
        if arts_citados and art_esp not in arts_citados:
            errores.append(
                f"- Artículo citado en enunciado ({', '.join(sorted(arts_citados))}) difiere del de referencia ('{art_esp}')."
            )

    return errores


def llamar_gemini(
    client: genai.Client,
    contents: str,
    config: types.GenerateContentConfig,
):
    """Llama a Gemini empezando por los modelos más rápidos, con pausa breve ante picos 429/503/504."""
    ultimo_error = None
    for idx, modelo in enumerate(FALLBACK_MODELS):
        try:
            return client.models.generate_content(
                model=modelo,
                contents=contents,
                config=config,
            )
        except (errors.ClientError, errors.ServerError) as e:
            ultimo_error = e
            if getattr(e, "code", None) in (404, 429, 503, 504):
                if idx < len(FALLBACK_MODELS) - 1:
                    time.sleep(1.5)
                continue
            raise
    raise ultimo_error


def buscar_cualquier_pregunta_cacheada_respaldo(
    ids_excluir: set[int],
    db_path: str = DB_PATH,
) -> tuple[int, str, int, PreguntaTest] | None:
    """
    Respaldo de emergencia si la API de Gemini sufre un corte temporal (503/504):
    obtiene una pregunta válida de `banco_preguntas` para no cancelar la tanda.
    """
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT bp.id, bp.fragmento_id, f.referencia, f.veces_usado,
                   bp.pregunta, bp.opciones_json, bp.indice_correcta, bp.explicacion
            FROM banco_preguntas bp
            JOIN fragmentos f ON f.id = bp.fragmento_id
            WHERE COALESCE(bp.oculta, 0) = 0
            ORDER BY RANDOM()
            LIMIT 25
            """
        )
        for pid, fid, ref, veces, preg, opc_json, idx_corr, expl in cursor.fetchall():
            if fid in ids_excluir:
                continue
            try:
                test = PreguntaTest(
                    pregunta=preg,
                    opciones=json.loads(opc_json),
                    indice_correcta=int(idx_corr),
                    explicacion=expl,
                )
                if not obtener_errores_longitud(test):
                    return int(fid), ref, int(veces), test
            except Exception:
                continue
    return None


def generar_pregunta_con_gemini(
    client: genai.Client,
    referencia: str,
    contenido: str,
    ejemplos: str,
    modalidad: str = "directa",
    es_repaso: bool = False,
    max_reintentos_resumen: int = 3,
) -> PreguntaTest:
    """
    Genera una pregunta tipo test con Gemini según la modalidad ('directa', 'negativa' o 'caso_practico')
    y valida/resume longitudes si exceden límites.
    """
    es_conceptual = "fragmento" in referencia.lower()
    tema_limpio = extraer_tema_de_referencia(referencia)
    contexto_normativo = formatear_contexto_normativo(referencia)
    prefijo_repaso = "🔄 [Repaso] " if es_repaso else ""

    if es_conceptual:
        if modalidad == "caso_practico":
            instruccion_modalidad = (
                "de SUPUESTO PRÁCTICO sencillo y realista aplicado a un Ordenanza del Ayuntamiento de Córdoba "
                f"(en materia de '{tema_limpio}', resolviendo una situación cotidiana en conserjería, registro o atención al ciudadano "
                "según las reglas del texto). NUNCA escribas la palabra 'Fragmento' en el enunciado ni en la explicación. "
                f"Empieza el enunciado con '{prefijo_repaso}[Caso práctico]'"
            )
        elif modalidad == "negativa":
            instruccion_modalidad = (
                "en negativo, empezando situando claramente la materia o concepto concreto del texto "
                "(ej. 'En materia de atención al ciudadano...', 'Respecto a las notificaciones electrónicas...', 'Sobre el derecho de petición...'), "
                "seguido de 'señale la afirmación INCORRECTA:'. NUNCA escribas 'Fragmento X'. "
                "Haz que la opción incorrecta contenga un error claro y evidente frente al texto"
            )
        else:
            instruccion_modalidad = (
                "directa y clara de nivel Ordenanza, empezando situando claramente el concepto o materia concreta del texto "
                "(ej. 'En materia de atención al ciudadano...', 'Sobre los bucles de inducción magnética...', 'Respecto a la notificación en papel...'). "
                "NUNCA menciones 'Fragmento X'. Pregunta por un dato clave, plazo, clasificación o regla práctica del texto con opciones breves"
            )
    else:
        if modalidad == "caso_practico":
            instruccion_modalidad = (
                "de SUPUESTO PRÁCTICO sencillo y realista aplicado a un Ordenanza del Ayuntamiento de Córdoba "
                f"(citando expresamente {contexto_normativo} para resolver una duda cotidiana en conserjería o atención al ciudadano). "
                f"Empieza el enunciado con '{prefijo_repaso}[Caso práctico]'"
            )
        elif modalidad == "negativa":
            instruccion_modalidad = (
                f"en negativo, empezando obligatoriamente con '{prefijo_repaso}Según el {contexto_normativo}, señale la afirmación INCORRECTA sobre [indica brevemente de qué trata el artículo]:'. "
                "Haz que la opción incorrecta contenga un error claro y evidente frente al texto literal, sin retorcer el lenguaje"
            )
        else:
            instruccion_modalidad = (
                f"directa y clara de nivel Ordenanza, empezando obligatoriamente situando la norma y artículo (ej. '{prefijo_repaso}Según el {contexto_normativo}, ...'). "
                "Pregunta por la idea principal o dato clave del artículo con opciones breves y claras"
            )

    bloque_ejemplos = ""
    if ejemplos:
        bloque_ejemplos = (
            "\nEJEMPLOS DE REFERENCIA DE CLASE (imita su estilo, tono jurídico y nivel de dificultad):\n"
            f"\"\"\"\n{ejemplos}\n\"\"\"\n"
        )

    etiqueta_origen = (
        f"MATERIA / TEMARIO DE APUNTES: {tema_limpio} (temario conceptual sin numeración de artículo; NO escribas 'Fragmento')"
        if es_conceptual
        else f"NORMA Y ARTÍCULO: {contexto_normativo}"
    )
    regla_cita = (
        f"citando la materia/norma concreta mencionada en el texto (NUNCA escribas 'Fragmento')"
        if es_conceptual
        else f"citando '{contexto_normativo}'"
    )

    prompt = f"""Genera una pregunta tipo test de oposición de ORDENANZA (Agrupación Profesional) a partir del siguiente texto del temario:

{etiqueta_origen}
TEXTO LITERAL:
\"\"\"
{contenido}
\"\"\"
{bloque_ejemplos}
MODALIDAD REQUERIDA EN ESTE TURNO: Redacta una pregunta {instruccion_modalidad}.
Recuerda:
- Empieza SIEMPRE situando claramente el tema, concepto o norma en el enunciado para que el opositor sepa de qué se habla.
- Nivel accesible y práctico de Ordenanza (evita preguntas oscuras o rebuscadas).
- Longitudes: pregunta <= 280 caracteres, cada una de las 4 opciones <= 95 caracteres (preferiblemente cortas y claras), explicacion <= 190 caracteres {regla_cita} y sin mencionar letras A/B/C/D."""

    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=PreguntaTest,
        temperature=0.4,
    )

    max_reintentos_validacion = 2
    for intento_val in range(max_reintentos_validacion + 1):
        prompt_actual = prompt if intento_val == 0 else (
            prompt + "\n\nCORRECCIÓN OBLIGATORIA: En el intento anterior se detectaron estos errores que debes corregir:\n"
            + "\n".join(errores_val)
        )
        response = llamar_gemini(
            client=client,
            contents=prompt_actual,
            config=config,
        )
        pregunta_test = PreguntaTest.model_validate_json(response.text)

        intento = 0
        errores = obtener_errores_longitud(pregunta_test, max_opcion=TELEGRAM_MAX_OPCION_NUEVA)
        while errores and intento < max_reintentos_resumen:
            intento += 1
            print(
                f"[Aviso] Límites de Telegram superados (intento de resumen {intento}/{max_reintentos_resumen}):"
            )
            for err in errores:
                print(f"  {err}")

            prompt_resumen = f"""El siguiente JSON generado supera los límites máximos de caracteres de Telegram:
{json.dumps(pregunta_test.model_dump(), ensure_ascii=False, indent=2)}

Problemas detectados:
{chr(10).join(errores)}

Por favor, resume y acorta los textos afectados manteniendo el rigor jurídico, la referencia exacta a '{referencia}', la homogeneidad de las 4 opciones y el mismo indice_correcta, cumpliendo estrictamente:
- pregunta: máximo 280 caracteres (límite absoluto 300).
- cada opción de opciones: máximo 95 caracteres.
- explicacion: máximo 190 caracteres (límite absoluto 200).

Texto original de referencia ({referencia}):
\"\"\"
{contenido}
\"\"\""""

            response = llamar_gemini(
                client=client,
                contents=prompt_resumen,
                config=config,
            )
            pregunta_test = PreguntaTest.model_validate_json(response.text)
            errores = obtener_errores_longitud(pregunta_test, max_opcion=TELEGRAM_MAX_OPCION_NUEVA)

        errores_val = validar_pregunta_post_generacion(pregunta_test, referencia)
        if not errores_val:
            return pregunta_test

        print(
            f"[Aviso validador] Pregunta rechazada para '{referencia}' "
            f"(intento {intento_val + 1}/{max_reintentos_validacion + 1}): {'; '.join(errores_val)}"
        )

    msg_descarte = f"[Descarte validador] Descartada tras {max_reintentos_validacion} reintentos para '{referencia}': {'; '.join(errores_val)}"
    print(msg_descarte)
    raise ValueError(msg_descarte)


def mezclar_opciones_test(
    test: PreguntaTest,
    posicion_objetivo: int | None = None,
) -> PreguntaTest:
    """
    Baraja criptográficamente el orden de las 4 opciones en Python para eliminar el sesgo
    de posición de la IA (que tiende a colocar la respuesta correcta en la opción A) y
    actualiza `indice_correcta` a la nueva posición real.
    """
    rng = secrets.SystemRandom()
    opciones_originales = list(test.opciones)
    idx_correcta_orig = test.indice_correcta

    if len(opciones_originales) != 4 or not (0 <= idx_correcta_orig <= 3):
        return test

    texto_correcto = opciones_originales[idx_correcta_orig]
    distractores = [
        op for i, op in enumerate(opciones_originales) if i != idx_correcta_orig
    ]
    rng.shuffle(distractores)

    nueva_pos = (
        posicion_objetivo
        if posicion_objetivo in (0, 1, 2, 3)
        else rng.randint(0, 3)
    )
    nuevas_opciones = list(distractores)
    nuevas_opciones.insert(nueva_pos, texto_correcto)

    test.opciones = nuevas_opciones
    test.indice_correcta = nueva_pos
    return test


def incrementar_uso_fragmento(
    fragmento_id: int,
    db_path: str = DB_PATH,
) -> None:
    """Incrementa `veces_usado` del fragmento utilizado."""
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE fragmentos SET veces_usado = veces_usado + 1 WHERE id = ?",
            (fragmento_id,),
        )
        conn.commit()


def construir_cabecera_tanda(
    items_tanda: list[tuple[str, bool]]
) -> str:
    """Construye el mensaje de cabecera personalizado con las referencias de la tanda."""
    hora_utc = datetime.now(timezone.utc).hour
    if hora_utc < 11:
        franja = "☀️ TANDA DE MAÑANA (09:00 h)"
    elif hora_utc < 16:
        franja = "🕑 TANDA DE MEDIODÍA (14:00 h)"
    else:
        franja = "🌙 TANDA DE NOCHE (20:00 h)"

    etiquetas = [
        f"{ref} 🔄" if es_rep else ref for ref, es_rep in items_tanda
    ]
    referencias = ", ".join(etiquetas)
    num_repasos = sum(1 for _, es_rep in items_tanda if es_rep)
    nota_repaso = (
        f"\n🔄 _Incluye {num_repasos} repaso(s) extra personalizado(s) de artículos que fallaste anteriormente._"
        if num_repasos > 0
        else ""
    )
    return (
        f"📌 *{franja} — {len(items_tanda)} PREGUNTAS*\n"
        f"📚 *Artículos en juego:* {referencias}\n"
        f"🏛️ _Nivel Ordenanza: preguntas claras, 1 en negativo y 1 supuesto práctico._"
        f"{nota_repaso}"
    )


def debe_enviar_tip_hoy() -> bool:
    """
    Determina si corresponde enviar el TIP DE HOY (al final del día en la tanda de las 20:00 h,
    o cuando se fuerza mediante ENVIAR_TIP=1).
    """
    forzar = os.getenv("ENVIAR_TIP", "").strip().lower()
    if forzar in ("1", "true", "si", "sí", "always"):
        return True
    if forzar in ("0", "false", "no"):
        return False
    hora_utc = datetime.now(timezone.utc).hour
    return hora_utc >= 17


def debe_enviar_informe_semanal() -> bool:
    """
    Determina si corresponde enviar el Informe Semanal de estudio (domingos en la tanda de noche
    de las 20:00 h, o si se fuerza con ENVIAR_INFORME_SEMANAL=1).
    """
    forzar = os.getenv("ENVIAR_INFORME_SEMANAL", "").strip().lower()
    if forzar in ("1", "true", "si", "sí", "always"):
        return True
    if forzar in ("0", "false", "no"):
        return False
    ahora = datetime.now(timezone.utc)
    return ahora.weekday() == 6 and ahora.hour >= 17


def generar_y_guardar_tip_de_hoy(
    client: genai.Client,
    db_path: str = DB_PATH,
) -> str:
    """
    Selecciona un fragmento sobre el que aún no se haya generado un TIP (o el menos usado para tips),
    consulta los tips anteriores para no repetir nunca la misma idea, y guarda el nuevo TIP en SQLite.
    """
    inicializar_tablas_auxiliares(db_path)
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT f.id, f.referencia, f.contenido, COUNT(t.id) AS num_tips
            FROM fragmentos f
            LEFT JOIN tips_enviados t ON f.id = t.fragmento_id
            GROUP BY f.id
            ORDER BY num_tips ASC, RANDOM()
            LIMIT 1
            """
        )
        fila = cursor.fetchone()
        if not fila:
            raise ValueError("No hay fragmentos en la base de datos para generar el TIP DE HOY.")
        frag_id, referencia, contenido, _ = fila

        cursor.execute(
            "SELECT referencia, tip FROM tips_enviados ORDER BY id DESC LIMIT 15"
        )
        tips_recientes = cursor.fetchall()

    resumen_previos = ""
    if tips_recientes:
        lista_previos = "\n".join(f"- [{ref}]: {txt[:120]}..." for ref, txt in tips_recientes)
        resumen_previos = (
            "\nTIPS ENVIADOS EN DÍAS ANTERIORES (NO repitas estas ideas ni estos trucos):\n"
            f"{lista_previos}\n"
        )

    prompt_tip = f"""Redacta una píldora de estudio memorable y directa para opositores de Ordenanza del Ayuntamiento de Córdoba a partir de este precepto del temario:

REFERENCIA: {referencia}
TEXTO LITERAL:
\"\"\"
{contenido}
\"\"\"
{resumen_previos}
INSTRUCCIONES DE FORMATO:
1. Empieza OBLIGATORIAMENTE con esta primera línea exacta:
💡 *TIP DE HOY*
2. En la segunda línea indica en negrita la referencia: *{referencia}*
3. En 3 a 5 líneas claras y muy visuales (usando viñetas cortas), destaca la IDEA FUNDAMENTAL del precepto, la "trampa típica de examen" que suelen poner los tribunales (plazos, mayorías, órgano competente o excepción) y una regla mnemotécnica o clave rápida para no fallarla nunca.
4. No superes los 850 caracteres en total y usa formato Markdown compatible con Telegram (*negrita*, _cursiva_)."""

    config = types.GenerateContentConfig(
        temperature=0.5,
    )
    response = llamar_gemini(client=client, contents=prompt_tip, config=config)
    texto_tip = response.text.strip()
    if not texto_tip.startswith("💡"):
        texto_tip = f"💡 *TIP DE HOY*\n\n{texto_tip}"

    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO tips_enviados (fragmento_id, referencia, tip) VALUES (?, ?, ?)",
            (frag_id, referencia, texto_tip),
        )
        conn.commit()

    return texto_tip


def enviar_poll_telegram(
    bot_token: str,
    channel_id: str,
    test: PreguntaTest,
) -> dict:
    """Envía la pregunta tipo test a un chat o canal de Telegram usando sendPoll en modo quiz."""
    url = f"https://api.telegram.org/bot{bot_token}/sendPoll"
    es_canal_o_grupo = str(channel_id).startswith("-") or str(channel_id).startswith("@")

    payload = {
        "chat_id": channel_id,
        "question": test.pregunta,
        "options": test.opciones,
        "type": "quiz",
        "correct_option_id": test.indice_correcta,
        "explanation": test.explicacion,
        "is_anonymous": es_canal_o_grupo,
    }

    resp = requests.post(url, json=payload, timeout=20)
    if resp.status_code == 403 or (resp.status_code == 400 and "chat not found" in resp.text.lower()):
        desactivar_suscriptor(channel_id)
        raise RuntimeError(f"Suscriptor {enmascarar_id(channel_id)} inactivo/no encontrado (desactivado).")
    datos = resp.json()
    if not resp.ok or not datos.get("ok"):
        raise RuntimeError(f"Error al enviar Poll a {enmascarar_id(channel_id)} (HTTP {resp.status_code})")
    return datos


def imprimir_resultado_consola(
    num_orden: int,
    total_tanda: int,
    modalidad: str,
    es_repaso: bool,
    frag_id: int,
    referencia: str,
    veces_usado_previo: int,
    test: PreguntaTest,
) -> None:
    """Imprime la pregunta generada formateada por consola para su revisión."""
    letras = ["A", "B", "C", "D"]
    etiq_repaso = " | REPASO DE FALLO 🔄" if es_repaso else ""
    print("=" * 72)
    print(f"  PREGUNTA {num_orden}/{total_tanda} [{modalidad.upper()}{etiq_repaso}]")
    print("=" * 72)
    print(
        f"Fragmento seleccionado : ID {frag_id} | {referencia} (usos previos: {veces_usado_previo} -> ahora: {veces_usado_previo + 1})"
    )
    print("-" * 72)
    print(f"\nPREGUNTA ({len(test.pregunta)}/{TELEGRAM_MAX_PREGUNTA} caracteres):")
    print(f"  {test.pregunta}\n")
    print("OPCIONES:")
    for idx, opcion in enumerate(test.opciones):
        marcador = "✅" if idx == test.indice_correcta else "  "
        letra = letras[idx] if idx < len(letras) else str(idx)
        print(
            f"  {marcador} {letra}) {opcion}  [{len(opcion)}/{TELEGRAM_MAX_OPCION} chars]"
        )

    letra_correcta = letras[test.indice_correcta]
    print(f"\nRESPUESTA CORRECTA : Opción {letra_correcta} (índice {test.indice_correcta})")
    print(
        f"EXPLICACIÓN ({len(test.explicacion)}/{TELEGRAM_MAX_EXPLICACION} caracteres):"
    )
    print(f"  {test.explicacion}")
    print("=" * 72)


def main() -> None:
    load_dotenv()
    api_key = os.getenv("GEMINI_API_KEY")
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    channel_id = os.getenv("TELEGRAM_CHANNEL_ID")

    if not api_key or api_key == "tu_api_key_de_gemini_aqui":
        print(
            "Error: No se ha configurado GEMINI_API_KEY en .env.",
            file=sys.stderr,
        )
        sys.exit(1)

    inicializar_tablas_auxiliares(DB_PATH)
    clave_tanda = obtener_clave_tanda_actual()

    if os.getenv("GITHUB_EVENT_NAME") == "schedule" and tanda_ya_enviada(clave_tanda, DB_PATH):
        print(f"ℹ️ La tanda '{clave_tanda}' ya fue enviada hoy. Saliendo sin duplicar.")
        return

    destinatarios = []
    if bot_token and bot_token != "tu_bot_token_de_telegram_aqui":
        destinatarios = sincronizar_suscriptores(bot_token, channel_id, DB_PATH)
        print(f"Suscriptores activos detectados: {len(destinatarios)}")

    fragmentos = obtener_fragmentos_nuevos_tanda(NUM_PREGUNTAS_POR_TANDA, DB_PATH)
    ejemplos = leer_ejemplos_clase()
    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=25000,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )

    total = len(fragmentos)
    print(f"\nGenerando las {total} preguntas nuevas comunes y guardándolas en caché...\n")

    # 1. Generar las 5 preguntas comunes nuevas y guardarlas en `banco_preguntas`
    preguntas_comunes: list[tuple[int, str, int, str, int, PreguntaTest]] = []
    rng = secrets.SystemRandom()
    bolsa_posiciones = [0, 1, 2, 3]
    while len(bolsa_posiciones) < total:
        bolsa_posiciones.append(rng.randint(0, 3))
    rng.shuffle(bolsa_posiciones)

    for idx, (frag_id, referencia, contenido, veces_usado) in enumerate(fragmentos, start=1):
        if idx == total:
            modalidad = "caso_practico"
        elif idx == total - 1:
            modalidad = "negativa"
        else:
            modalidad = "directa"

        try:
            pregunta_test = generar_pregunta_con_gemini(
                client=client,
                referencia=referencia,
                contenido=contenido,
                ejemplos=ejemplos,
                modalidad=modalidad,
                es_repaso=False,
            )
            pregunta_test = mezclar_opciones_test(
                pregunta_test,
                posicion_objetivo=bolsa_posiciones[idx - 1],
            )
            pregunta_id = guardar_en_banco_preguntas(frag_id, modalidad, pregunta_test, DB_PATH)
        except Exception as e:
            print(f"[Aviso] Corte temporal en Gemini ({type(e).__name__}); usando respaldo de caché...")
            respaldo = buscar_cualquier_pregunta_cacheada_respaldo(
                {p[0] for p in preguntas_comunes}, DB_PATH
            )
            if not respaldo:
                raise
            frag_id, referencia, veces_usado, pregunta_test = respaldo
            pregunta_test = mezclar_opciones_test(
                pregunta_test,
                posicion_objetivo=bolsa_posiciones[idx - 1],
            )
            pregunta_id = guardar_en_banco_preguntas(frag_id, modalidad, pregunta_test, DB_PATH)

        imprimir_resultado_consola(
            idx, total, modalidad, False, frag_id, referencia, veces_usado, pregunta_test
        )
        preguntas_comunes.append(
            (frag_id, referencia, veces_usado, modalidad, pregunta_id, pregunta_test)
        )
        incrementar_uso_fragmento(frag_id, DB_PATH)

    # 2. Enviar a cada suscriptor su batería personalizada:
    #    las 5 preguntas comunes nuevas + hasta 2 repasos EXTRA de SUS propios fallos (reutilizando banco_preguntas a coste 0)
    omitir_cabecera = os.getenv("OMITIR_CABECERA", "").strip() == "1"
    for dest_id in destinatarios:
        repasos_usuario = obtener_repasos_personales(dest_id, MAX_REPASOS_POR_TANDA, DB_PATH)
        # Lista final de envío: (frag_id, referencia, es_repaso, pregunta_id, PreguntaTest)
        tanda_usuario: list[tuple[int, str, bool, int, PreguntaTest]] = []
        ids_en_tanda: set[int] = set()

        for c_frag_id, c_ref, _, _, c_pid, c_test in preguntas_comunes:
            if c_frag_id not in ids_en_tanda:
                tanda_usuario.append((c_frag_id, c_ref, False, c_pid, c_test))
                ids_en_tanda.add(c_frag_id)

        for r_frag_id, r_ref, r_cont in repasos_usuario:
            if r_frag_id in ids_en_tanda:
                continue
            cacheada = buscar_pregunta_cacheada_no_vista(dest_id, r_frag_id, DB_PATH)
            if cacheada:
                p_id, p_test = cacheada
            else:
                try:
                    p_test = generar_pregunta_con_gemini(
                        client=client,
                        referencia=r_ref,
                        contenido=r_cont,
                        ejemplos=ejemplos,
                        modalidad="directa",
                        es_repaso=True,
                    )
                    p_test = mezclar_opciones_test(p_test)
                    p_id = guardar_en_banco_preguntas(r_frag_id, "repaso", p_test, DB_PATH)
                except Exception as e:
                    print(
                        f"[Aviso] Corte temporal en Gemini al generar repaso ({type(e).__name__}); "
                        f"se mantiene pendiente para el próximo turno."
                    )
                    continue

            p_test_barajada = mezclar_opciones_test(p_test)
            # Asegurar prefijo visual de repaso sin superar los 300 chars de Telegram
            if not p_test_barajada.pregunta.startswith("🔄"):
                candidato = f"🔄 [Repaso] {p_test_barajada.pregunta}"
                if len(candidato) <= TELEGRAM_MAX_PREGUNTA:
                    p_test_barajada.pregunta = candidato
            tanda_usuario.append((r_frag_id, r_ref, True, p_id, p_test_barajada))
            ids_en_tanda.add(r_frag_id)

        cabecera_usuario = construir_cabecera_tanda(
            [(ref, es_rep) for _, ref, es_rep, _, _ in tanda_usuario]
        )
        if not omitir_cabecera:
            try:
                enviar_mensaje_telegram(bot_token, dest_id, cabecera_usuario)
            except Exception as e:
                print(f"[Aviso] Error enviando cabecera a {enmascarar_id(dest_id)}: {type(e).__name__}")

        enviadas_usuario = 0
        for p_frag_id, p_ref, p_es_rep, p_id, p_test in tanda_usuario:
            try:
                res_poll = enviar_poll_telegram(bot_token, dest_id, p_test)
                poll_id = res_poll.get("result", {}).get("poll", {}).get("id")
                registrar_encuesta_enviada(
                    poll_id=poll_id,
                    chat_id=dest_id,
                    fragmento_id=p_frag_id,
                    referencia=p_ref,
                    indice_correcta=p_test.indice_correcta,
                    pregunta_id=p_id,
                    db_path=DB_PATH,
                )
                if p_es_rep:
                    limpiar_fallo_personal_enviado(dest_id, p_frag_id, DB_PATH)
                enviadas_usuario += 1
            except Exception as e:
                print(f"[Aviso] No se pudo enviar Poll a {enmascarar_id(dest_id)}: {e}")

        print(
            f"✅ Tanda personalizada ({enviadas_usuario}/{len(tanda_usuario)}, repasos={len(repasos_usuario)}) enviada a {enmascarar_id(dest_id)}."
        )
        time.sleep(0.5)

    registrar_tanda_enviada(clave_tanda, DB_PATH)

    # 3. Al final del día (tanda de las 20:00 h o si se fuerza ENVIAR_TIP=1), enviar el TIP DE HOY
    if debe_enviar_tip_hoy():
        print("\nGenerando 💡 TIP DE HOY (cierre del día)...")
        try:
            texto_tip = generar_y_guardar_tip_de_hoy(client=client, db_path=DB_PATH)
            print("\n" + "=" * 72)
            print(texto_tip)
            print("=" * 72 + "\n")

            if destinatarios:
                time.sleep(1.5)
                for dest_id in destinatarios:
                    try:
                        enviar_mensaje_telegram(bot_token, dest_id, texto_tip)
                    except Exception as e:
                        print(f"[Aviso] Error enviando TIP DE HOY a {enmascarar_id(dest_id)}: {type(e).__name__}")
                print("✅ 💡 TIP DE HOY enviado a todos los suscriptores.")
        except Exception as e:
            print(f"[Aviso] No se pudo generar el TIP DE HOY por corte temporal de Gemini ({type(e).__name__}); se continúa sin perder el progreso.")

    # 4. Los domingos por la noche (o si ENVIAR_INFORME_SEMANAL=1), enviar el Informe Semanal a cada usuario
    if debe_enviar_informe_semanal() and destinatarios:
        print("\nGenerando y enviando 📊 INFORMES SEMANALES personalizados...")
        with sqlite3.connect(DB_PATH) as conn:
            nombres_map = {
                cid: descifrar_nombre(nom, bot_token)
                for cid, nom in conn.execute("SELECT chat_id, nombre FROM suscriptores").fetchall()
            }

        for dest_id in destinatarios:
            informe = construir_informe_semanal_usuario(
                dest_id,
                nombres_map.get(dest_id, "Opositor/a"),
                dias=7,
                db_path=DB_PATH,
            )
            if informe:
                try:
                    enviar_mensaje_telegram(bot_token, dest_id, informe)
                    print(f"  ✅ Informe semanal enviado a suscriptor {enmascarar_id(dest_id)}")
                except Exception as e:
                    print(f"  [Aviso] Error enviando informe semanal a {enmascarar_id(dest_id)}: {type(e).__name__}")

            podio = construir_podio_semanal(
                bot_token=bot_token,
                chat_id_solicitante=dest_id,
                dias=7,
                db_path=DB_PATH,
            )
            if podio:
                try:
                    enviar_mensaje_telegram(bot_token, dest_id, podio)
                    print(f"  🏆 Podio semanal enviado a suscriptor {enmascarar_id(dest_id)}")
                except Exception as e:
                    print(f"  [Aviso] Error enviando podio semanal a {enmascarar_id(dest_id)}: {type(e).__name__}")

    # 5. Limpieza dominical RGPD: purgar por completo de la BD a quienes bloquearon o se dieron de baja
    if debe_enviar_informe_semanal() or os.getenv("PURGAR_INACTIVOS", "").strip() == "1":
        eliminados = purgar_usuarios_inactivos(DB_PATH)
        print(
            f"🧹 Limpieza dominical RGPD: {eliminados} usuario(s) inactivo(s)/bloqueado(s) eliminados por completo de {DB_PATH}."
        )


if __name__ == "__main__":
    main()
