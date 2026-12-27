from datetime import datetime, timezone
import json
import os
import re
import sqlite3


DB_PATH = "temario.db"
OUTPUT_DIR = "docs"
OUTPUT_JSON = os.path.join(OUTPUT_DIR, "preguntas.json")


def limpiar_titulo_tema(tema_raw: str) -> str:
    """Devuelve un nombre legible y ordenado del tema para mostrar en el selector web."""
    t = tema_raw.strip()
    t = re.sub(r"\s*-\s*", " - ", t)
    return re.sub(r"\s+", " ", t)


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
    temas_conteo: dict[str, int] = {}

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
        clave_dedup = preg_limpia.lower()
        if clave_dedup in vistas_texto:
            continue
        vistas_texto.add(clave_dedup)

        tema_raw = ref.split(" | ", 1)[0] if " | " in ref else "Temario General"
        tema = limpiar_titulo_tema(tema_raw)
        articulo = ref.split(" | ", 1)[1].strip() if " | " in ref else ref

        temas_conteo[tema] = temas_conteo.get(tema, 0) + 1
        preguntas_limpias.append(
            {
                "id": int(pid),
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
            {"nombre": nombre, "total": count}
            for nombre, count in sorted(temas_conteo.items(), key=lambda x: x[0])
        ],
        "preguntas": preguntas_limpias,
    }

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print("Conteo por tema exportado:")
    for t_info in payload["temas"]:
        print(f"  - {t_info['nombre']}: {t_info['total']}")

    return len(preguntas_limpias)


if __name__ == "__main__":
    total = exportar_preguntas_web()
    print(f"✅ Exportadas {total} preguntas únicas a '{OUTPUT_JSON}' (0 datos personales).")
