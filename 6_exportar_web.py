from datetime import datetime, timezone
import json
import os
import re
import sqlite3


DB_PATH = "temario.db"
OUTPUT_DIR = "docs"
OUTPUT_JSON = os.path.join(OUTPUT_DIR, "preguntas.json")


TEMAS_CANONICOS: list[tuple[int, str, tuple[str, ...]]] = [
    (1, "Tema 1 · Constitución Española", ("constitucion", "constitución")),
    (2, "Tema 2 · Ley 7/1985 Bases del Régimen Local", ("7 - 1985", "7-1985")),
    (3, "Tema 3 · RD 2568/1986 (ROF)", ("2568",)),
    (4, "Tema 4 · TREBEP (Estatuto Básico del Empleado Público)", ("trebep",)),
    (5, "Tema 5 · Convenio Colectivo Ayto. Córdoba", ("convenio",)),
    (6, "Tema 6 · LO 3/2007 de Igualdad", ("3 - 2007", "3-2007")),
    (7, "Tema 7 · Ley 12/2007 de Igualdad de Andalucía", ("12 - 2007", "12-2007")),
    (8, "Tema 8 · LO 1/2004 Violencia de Género", ("1 - 2004", "1-2004")),
    (9, "Tema 9 · Ley 13/2007 Protección contra la Violencia (Andalucía)", ("13 - 2007", "13-2007")),
    (10, "Tema 10 · Relaciones con la Administración", ("relaciones",)),
    (11, "Tema 11 · Ley 31/1995 de Prevención de Riesgos Laborales", ("31 - 1995", "31-1995")),
    (12, "Tema 12 · Máquinas de Reprografía y Papel", ("máquinas", "maquinas", "papel")),
    (13, "Tema 13 · Emergencias y Autoprotección Ayto. Córdoba", ("emergencias",)),
    (14, "Tema 14 · Manipulación Manual de Cargas", ("cargas",)),
]


def resolver_tema_canonico(tema_raw: str) -> tuple[int, str]:
    """Devuelve `(tema_id, etiqueta_bonita)` estable para el selector y filtrado web."""
    t_low = tema_raw.strip().lower()
    # Comprobar primero los patrones con prefijo numérico de 2 dígitos (ej. 13-2007 antes que 3-2007)
    for tid, etiqueta, claves in sorted(TEMAS_CANONICOS, key=lambda x: x[0], reverse=True):
        if any(re.search(rf"(?<!\d){re.escape(c)}(?!\d)", t_low) for c in claves):
            return tid, etiqueta
    t = re.sub(r"\s*-\s*", " - ", tema_raw.strip())
    return 99, re.sub(r"\s+", " ", t)


def limpiar_titulo_tema(tema_raw: str) -> str:
    """Devuelve la etiqueta canónica legible del tema."""
    return resolver_tema_canonico(tema_raw)[1]


def exportar_preguntas_web(
    db_path: str = DB_PATH,
    output_path: str = OUTPUT_JSON,
) -> int:
    """
    Exporta exclusivamente las preguntas anónimas de `banco_preguntas` a `docs/preguntas.json`
    para GitHub Pages. No incluye ningún dato personal ni identificadores de suscriptores (RGPD).
    """
    if not os.path.exists(db_path):
        raise FileNotFoundError(f"No existe la base de datos '{db_path}'.")

    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT bp.id, f.referencia, bp.modalidad, bp.pregunta,
                   bp.opciones_json, bp.indice_correcta, bp.explicacion
            FROM banco_preguntas bp
            JOIN fragmentos f ON f.id = bp.fragmento_id
            WHERE COALESCE(bp.oculta, 0) = 0
            ORDER BY bp.id DESC
            """
        )
        filas = cursor.fetchall()

    preguntas_limpias = []
    vistas_texto = set()
    temas_conteo: dict[int, dict[str, object]] = {}

    for pid, ref, modalidad, preg, opc_json, idx_corr, expl in filas:
        try:
            opciones = json.loads(opc_json)
            if not isinstance(opciones, list) or len(opciones) != 4:
                continue
            if idx_corr not in (0, 1, 2, 3):
                continue
        except Exception:
            continue

        # Quitar el prefijo visual de repaso de Telegram si estuviera en la pregunta cacheada
        preg_limpia = re.sub(r"^(?:🔄\s*)?(?:\[Repaso\]\s*)?", "", preg).strip()
        clave_dedup = (
            preg_limpia.lower(),
            tuple(str(o).strip().lower() for o in opciones),
        )
        if clave_dedup in vistas_texto:
            continue
        vistas_texto.add(clave_dedup)

        tema_raw = ref.split(" | ", 1)[0] if " | " in ref else "Temario General"
        tema_id, tema = resolver_tema_canonico(tema_raw)
        articulo = ref.split(" | ", 1)[1].strip() if " | " in ref else ref

        if tema_id not in temas_conteo:
            temas_conteo[tema_id] = {"tema_id": tema_id, "nombre": tema, "total": 0}
        temas_conteo[tema_id]["total"] = int(temas_conteo[tema_id]["total"]) + 1
        preguntas_limpias.append(
            {
                "id": int(pid),
                "tema_id": tema_id,
                "tema": tema,
                "articulo": articulo,
                "modalidad": modalidad or "directa",
                "pregunta": preg_limpia,
                "opciones": opciones,
                "indice_correcta": int(idx_corr),
                "explicacion": expl or "",
            }
        )

    payload = {
        "titulo": "OrdenanzaCordoba - Banco Oficial de Preguntas",
        "autor": "Pako García",
        "actualizado_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "total_preguntas": len(preguntas_limpias),
        "temas": [
            temas_conteo[tid]
            for tid in sorted(temas_conteo.keys())
        ],
        "preguntas": preguntas_limpias,
    }

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print("Conteo por tema exportado:")
    for t_info in payload["temas"]:
        print(f"  - {t_info['nombre']}: {t_info['total']}")

    # Sincronizar cifras del README.md automáticamente si existe
    readme_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md")
    if os.path.exists(readme_path):
        with sqlite3.connect(db_path) as conn:
            total_frags = conn.execute("SELECT COUNT(*) FROM fragmentos").fetchone()[0]
        with open(readme_path, "r", encoding="utf-8") as rf:
            readme_txt = rf.read()
        nuevo_txt = re.sub(
            r"\(\d+\s+temas\s+cargados,\s*\d+\s+bloques/artículos,\s*\d+\s+preguntas\s+activas\s+en\s+web\)",
            f"({len(payload['temas'])} temas cargados, {total_frags} bloques/artículos, {len(preguntas_limpias)} preguntas activas en web)",
            readme_txt,
        )
        nuevo_txt = re.sub(
            r"\(\d+\s+artículos/bloques\s+repartidos\s+en\s+\d+\s+documentos\)",
            f"({total_frags} artículos/bloques repartidos en {len(payload['temas'])} documentos)",
            nuevo_txt,
        )
        nuevo_txt = re.sub(
            r"\(actualmente\s+\*\*[\d.,+]+\s+preguntas\*\*\s+sin\s+duplicados\)",
            f"(actualmente **{len(preguntas_limpias)} preguntas** sin duplicados)",
            nuevo_txt,
        )
        if nuevo_txt != readme_txt:
            with open(readme_path, "w", encoding="utf-8") as wf:
                wf.write(nuevo_txt)

    return len(preguntas_limpias)


if __name__ == "__main__":
    total = exportar_preguntas_web()
    print(f"✅ Exportadas {total} preguntas únicas a '{OUTPUT_JSON}' (0 datos personales).")
