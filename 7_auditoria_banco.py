"""
Auditoría y limpieza de `banco_preguntas` en `temario.db`.

Detecta preguntas cuya norma o artículo citado en el enunciado no coincide con
la etiqueta (`fragmentos.referencia`), añade la columna `oculta` si no existe,
reasigna `fragmento_id` al fragmento correcto cuando existe en `fragmentos` y
marca `oculta = 1` cuando el artículo/norma no existe en los fragmentos activos.
"""

import re
import sqlite3

DB_PATH = "temario.db"

NORMA_A_TEMA = {
    "constitucion": "Tema1 - Constitucion",
    "ley_7_1985": "Tema2 - Ley - 7 - 1985",
    "rd_2568": "Tema3 - RD - 2568",
    "trebep": "Tema4 - TREBEP",
    "convenio": "Tema5 - convenio - ayun",
    "lo_3_2007": "Tema6 - Igualdad - 3 - 2007",
    "ley_12_2007": "Tema7 - Ley - 12 - 2007 - Igualdad - Andalucia",
    "lo_1_2004": "Tema8 - Ley - 1 - 2004 - Proteccion - violencia",
    "ley_13_2007": "Tema9 - Ley - 13 - 2007 - medidas - protencion",
    "relaciones_admin": "Tema10 - Relaciones - Administración",
    "ley_31_1995": "Tema11 Ley 31 - 1995",
    "maquinas_papel": "Tema - 12 - máquinas - papel",
    "emergencias": "Tema13 - Emergencias Ayto Cordoba",
    "cargas": "Tema 14 Cargas",
}


def norma_de_referencia(referencia: str) -> str | None:
    r = referencia.lower()
    if "constitucion" in r or "constitución" in r:
        return "constitucion"
    if "7 - 1985" in r or "7-1985" in r:
        return "ley_7_1985"
    if "2568" in r:
        return "rd_2568"
    if "trebep" in r:
        return "trebep"
    if "convenio" in r:
        return "convenio"
    if "3 - 2007" in r or "3-2007" in r:
        return "lo_3_2007"
    if "12 - 2007" in r or "12-2007" in r:
        return "ley_12_2007"
    if "1 - 2004" in r or "1-2004" in r:
        return "lo_1_2004"
    if "13 - 2007" in r or "13-2007" in r:
        return "ley_13_2007"
    if "relaciones" in r:
        return "relaciones_admin"
    if "31-1995" in r or "31 - 1995" in r:
        return "ley_31_1995"
    if "máquinas" in r or "papel" in r:
        return "maquinas_papel"
    if "emergencias" in r:
        return "emergencias"
    if "cargas" in r:
        return "cargas"
    return None


def detectar_norma_probable(pregunta: str, explicacion: str) -> str | None:
    t = f"{pregunta} {explicacion or ''}".lower()
    # Orden específico para evitar falsos positivos con "Ayuntamiento de Córdoba" o "emergencia"
    if any(k in t for k in ("31/1995", "31-1995", "31 - 1995", "tema11", "lprl", "prevención de riesgos laborales")):
        return "ley_31_1995"
    if any(k in t for k in ("487/1997", "manipulación manual de cargas")):
        return "cargas"
    if any(k in t for k in (
        "reprografía", "fotocopiadora", "plastificadora", "encuadernadora",
        "destructora", "guillotina", "tóner", "gramaje", "din a4",
        "papel vegetal", "máquinas y material de oficina", "tipos de papel",
        "manejo de papel", "conservación de material de oficina y papel",
        "escaneo", "resolución de imagen", "puntos por pulgada", "impresora", "cizalla",
        "tema 12", "porteros/as",
    )):
        return "maquinas_papel"
    if any(k in t for k in ("plan de autoprotección", "plan de emergencia", "evacuación", "extintor")):
        return "emergencias"
    if any(k in t for k in ("constitución española", "constitución,", " ce,", " ce ", "de la constitución", "artículo 156", "artículo 157", "artículo 158")):
        return "constitucion"
    if any(k in t for k in ("7/1985", "lbrl", "bases del régimen local")):
        return "ley_7_1985"
    if any(k in t for k in ("2568/1986", " rof", "organización, funcionamiento y régimen jurídico")):
        return "rd_2568"
    if any(k in t for k in ("trebep", "estatuto básico del empleado público", "5/2015")):
        return "trebep"
    if any(k in t for k in ("3/2007", "ley orgánica 3/2007")):
        return "lo_3_2007"
    if any(k in t for k in ("12/2007", "igualdad de género en andalucía", "igualdad de andalucía")):
        return "ley_12_2007"
    if any(k in t for k in ("1/2004", "violencia de género")) and "13/2007" not in t and "andalucía" not in t:
        return "lo_1_2004"
    if any(k in t for k in ("13/2007", "prevención y protección integral contra la violencia")):
        return "ley_13_2007"
    if any(k in t for k in ("convenio colectivo", "acuerdo regulador")):
        return "convenio"
    if any(k in t for k in (
        "relaciones con la administración", "relaciones con las administraciones",
        "relación con la ciudadanía", "atención al ciudadano", "atención ciudadana",
        "oficina de registro", "registro electrónico", "39/2015",
        "notificaciones administrativas", "notificación electrónica", "tema 10",
    )):
        return "relaciones_admin"
    return None


def extraer_articulo_enunciado(pregunta: str) -> str | None:
    m = re.search(r"(?:art[íi]culo|art\.?)\s+(\d+(?:\s+(?:bis|ter|quater))?)", pregunta, re.IGNORECASE)
    if not m:
        return None
    return re.sub(r"\s+", " ", m.group(1).lower())


def extraer_articulo_referencia(referencia: str) -> str | None:
    m = re.search(r"art[íi]culo\s+(\d+(?:\s+(?:bis|ter|quater))?)", referencia, re.IGNORECASE)
    if not m:
        return None
    return re.sub(r"\s+", " ", m.group(1).lower())


def auditar_y_limpiar(db_path: str = DB_PATH) -> None:
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    cols = {r[1] for r in cur.execute("PRAGMA table_info(banco_preguntas)").fetchall()}
    if "oculta" not in cols:
        cur.execute("ALTER TABLE banco_preguntas ADD COLUMN oculta INTEGER DEFAULT 0")
        conn.commit()
        print("Columna 'oculta' añadida a banco_preguntas.")

    frags = cur.execute("SELECT id, referencia, contenido FROM fragmentos").fetchall()
    frags_por_tema: dict[str, list[tuple[int, str, str | None, str]]] = {}
    for fid, ref, cont in frags:
        tema = ref.split(" | ", 1)[0] if " | " in ref else ref
        frags_por_tema.setdefault(tema, []).append((fid, ref, extraer_articulo_referencia(ref), cont))

    rows = cur.execute(
        """
        SELECT bp.id, bp.fragmento_id, f.referencia, bp.pregunta, bp.explicacion, COALESCE(bp.oculta, 0)
        FROM banco_preguntas bp
        LEFT JOIN fragmentos f ON f.id = bp.fragmento_id
        ORDER BY bp.id
        """
    ).fetchall()

    sospechosas = []
    reasignadas = 0
    ocultadas = 0

    for bp_id, cur_fid, cur_ref, preg, expl, cur_oculta in rows:
        cur_ref = cur_ref or "SIN_FRAGMENTO"
        cur_tema = cur_ref.split(" | ", 1)[0] if " | " in cur_ref else cur_ref
        norma_etq = norma_de_referencia(cur_ref)
        norma_prob = detectar_norma_probable(preg, expl or "")
        art_enunc = extraer_articulo_enunciado(preg)
        art_ref = extraer_articulo_referencia(cur_ref)

        motivos = []
        if norma_prob and norma_etq and norma_prob != norma_etq:
            motivos.append(f"norma citada ({NORMA_A_TEMA.get(norma_prob, norma_prob)}) != etiqueta ({cur_tema})")
        if art_enunc and art_ref and art_enunc != art_ref:
            motivos.append(f"artículo enunciado ({art_enunc}) != etiqueta ({art_ref})")
        elif art_enunc and not art_ref and norma_prob in ("constitucion", "ley_7_1985", "rd_2568", "trebep", "convenio", "lo_3_2007", "ley_12_2007", "lo_1_2004", "ley_13_2007", "ley_31_1995"):
            motivos.append(f"artículo enunciado ({art_enunc}) sin artículo en etiqueta")

        if not motivos:
            continue

        tema_objetivo = NORMA_A_TEMA.get(norma_prob) if norma_prob else cur_tema
        sospechosas.append((bp_id, cur_tema, f"{tema_objetivo}" + (f" | Art. {art_enunc}" if art_enunc else ""), "; ".join(motivos)))

        # Intentar reasignación exacta
        nuevo_fid = None
        cands = frags_por_tema.get(tema_objetivo, [])
        if cands:
            if art_enunc:
                for fid, _, f_art, _ in cands:
                    if f_art == art_enunc:
                        nuevo_fid = fid
                        break
            elif tema_objetivo in ("Tema - 12 - máquinas - papel", "Tema10 - Relaciones - Administración", "Tema13 - Emergencias Ayto Cordoba", "Tema 14 Cargas"):
                words = set(re.findall(r"[a-záéíóúñ]{4,}", f"{preg} {expl or ''}".lower()))
                best = max(cands, key=lambda c: len(words & set(re.findall(r"[a-záéíóúñ]{4,}", c[3].lower()))))
                nuevo_fid = best[0]

        if nuevo_fid and nuevo_fid != cur_fid:
            cur.execute("UPDATE banco_preguntas SET fragmento_id = ?, oculta = 0 WHERE id = ?", (nuevo_fid, bp_id))
            reasignadas += 1
        elif not nuevo_fid:
            cur.execute("UPDATE banco_preguntas SET oculta = 1 WHERE id = ?", (bp_id,))
            ocultadas += 1

    conn.commit()
    conn.close()

    print(f"Total analizadas: {len(rows)} | Sospechosas detectadas: {len(sospechosas)}")
    print(f"Reasignadas al fragmento correcto: {reasignadas} | Marcadas oculta=1: {ocultadas}")
    print("\nLista de sospechosas (id | tema asignado -> tema probable | motivo):")
    for bp_id, t_asig, t_prob, mot in sospechosas:
        print(f"  - ID {bp_id:4d} | {t_asig} -> {t_prob} | {mot}")


if __name__ == "__main__":
    auditar_y_limpiar()
