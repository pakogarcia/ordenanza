import glob
import os
import re
import sqlite3
import pymupdf  # fitz


DB_PATH = "temario.db"
INVENTARIO_PATH = "inventario_temario.txt"
CHUNK_SIZE = 1500
CHUNK_OVERLAP = 200
MAX_FRAGMENTO_CHARS = 4000


def obtener_archivos_pdf() -> list[str]:
    """Devuelve todos los archivos PDF presentes en la raíz del proyecto ordenados por nombre."""
    archivos = sorted(glob.glob("*.pdf"))
    if not archivos:
        raise FileNotFoundError(
            "No se encontró ningún archivo .pdf en la carpeta del proyecto."
        )
    return archivos


def nombre_tema_desde_archivo(ruta_pdf: str) -> str:
    """Genera un nombre legible del tema/ley a partir del nombre del archivo PDF."""
    base = os.path.splitext(os.path.basename(ruta_pdf))[0].strip()
    base_limpio = re.sub(r"[_]+", " ", base)
    base_limpio = re.sub(r"\s*-\s*", " - ", base_limpio)
    return base_limpio


def limpiar_texto_paginas(doc: pymupdf.Document) -> str:
    """Extrae el texto del PDF ordenado visualmente (sort=True) y limpia encabezados y pies."""
    paginas_lineas = []
    posibles_encabezados_pies = {}

    for page in doc:
        # sort=True ordena por coordenadas visuales (arriba a abajo), evitando desorden por cajas/marcos
        lineas = [
            line.strip()
            for line in page.get_text("text", sort=True).splitlines()
            if line.strip()
        ]
        paginas_lineas.append(lineas)
        if lineas:
            for candidata in (lineas[0], lineas[-1]):
                posibles_encabezados_pies[candidata] = (
                    posibles_encabezados_pies.get(candidata, 0) + 1
                )

    umbral_repeticion = max(3, len(doc) // 3)
    encabezados_pies_repetidos = {
        linea
        for linea, cuenta in posibles_encabezados_pies.items()
        if cuenta >= umbral_repeticion
        and not re.match(r"^(?:Art[íi]culo|Art\.)\s+\d+", linea)
    }

    patron_paginacion = re.compile(
        r"^(?:p[áa]gina\s*\d+(?:\s*de\s*\d+)?|\d+\s*/\s*\d+|-\s*\d+\s*-|\d+)$",
        re.IGNORECASE,
    )
    patron_estructura = re.compile(
        r"^(?:T[ÍI]TULO\s+[IVXLCDM0-9]+.*|T[ÍI]TULO\s+PRELIMINAR.*|"
        r"CAP[ÍI]TULO\s+(?:PRIMERO|SEGUNDO|TERCERO|CUARTO|QUINTO|SEXTO|[IVXLCDM0-9]+).*|"
        r"Secci[óo]n\s+\d+\.[ªaºo].*|"
        r"De la Organizaci[óo]n Territorial del Estado)$",
        re.IGNORECASE,
    )

    lineas_limpias = []
    for lineas in paginas_lineas:
        for idx, linea in enumerate(lineas):
            if (idx == 0 or idx == len(lineas) - 1) and (
                linea in encabezados_pies_repetidos or patron_paginacion.match(linea)
            ):
                continue
            if patron_estructura.match(linea):
                continue
            lineas_limpias.append(linea)

    return "\n".join(lineas_limpias)


def normalizar_espacios_y_saltos(texto: str) -> str:
    """Limpia saltos de línea de maquetación manteniendo saltos entre apartados lógicos."""
    lineas = [re.sub(r"\s+", " ", l).strip() for l in texto.splitlines() if l.strip()]
    if not lineas:
        return ""

    patron_nuevo_apartado = re.compile(
        r"^(?:\d+\.(?:\s|$)|\d+\.[ªaºo]\s|[a-zñ]\)\s|[a-zñ]\.\s|[•\-]\s)"
    )

    resultado = [lineas[0]]
    for linea in lineas[1:]:
        if patron_nuevo_apartado.match(linea):
            resultado.append("\n" + linea)
        elif resultado[-1] in ("•", "-") or re.match(r"^\d+\.$", resultado[-1]):
            resultado[-1] = f"{resultado[-1]} {linea}"
        else:
            resultado[-1] = f"{resultado[-1]} {linea}"

    return "".join(resultado).strip()


def _partir_fragmento_largo(referencia: str, contenido: str, max_chars: int = MAX_FRAGMENTO_CHARS) -> list[tuple[str, str]]:
    """Parte un fragmento que supera `max_chars` en sub-partes coherentes para no saturar prompts."""
    if len(contenido) <= max_chars:
        return [(referencia, contenido)]
    partes: list[tuple[str, str]] = []
    inicio = 0
    long_c = len(contenido)
    idx_parte = 1
    paso = 2200
    while inicio < long_c:
        fin = min(inicio + paso, long_c)
        if fin < long_c:
            corte = max(
                contenido.rfind(". ", inicio + paso // 2, fin),
                contenido.rfind("\n", inicio + paso // 2, fin),
            )
            if corte != -1:
                fin = corte + 1
        trozo = contenido[inicio:fin].strip()
        if trozo:
            etiqueta = referencia if idx_parte == 1 else f"{referencia} (parte {idx_parte})"
            partes.append((etiqueta, trozo))
            idx_parte += 1
        if fin >= long_c:
            break
        inicio = max(inicio + 1, fin)
    return partes


def dividir_en_fragmentos(texto: str, nombre_tema: str) -> list[tuple[str, str]]:
    """
    Divide el texto por artículos (incluyendo encabezados con sangría, ordinales 1º/1ª,
    bis/ter/quater y Disposiciones adicionales/transitorias/derogatorias/finales) y parte
    automáticamente cualquier fragmento que supere `MAX_FRAGMENTO_CHARS` (4.000).
    """
    # Insertar salto de línea si un encabezado 'Artículo X.' quedó al final de una línea tras un punto
    texto = re.sub(
        r"(?<=\.)\s+((?:Art[íi]culo|Art\.)\s+\d+\s*(?:[ºª]|\.[ºª])?\s*(?:bis|ter|quater)?\.)(?=\s|$)",
        r"\n\1",
        texto,
    )
    patron_articulo = re.compile(
        r"(?m)^\s*(?:"
        r"((?:Art[íi]culo|Art\.)\s+\d+\s*(?:[ºª]|\.[ºª])?\s*(?:bis|ter|quater)?)"
        r"(?=\s*(?:\.|—|-|:|$|\n|[A-ZÁÉÍÓÚÑ]))"
        r"(?!\s+(?:CE\b|LECrim\b|de\s+la\b|del\b))"
        r"|"
        r"(Disposici[oó]n\s+(?:adicional|transitoria|derogatoria|final)(?:\s+(?:[uú]nica|primera|segunda|tercera|cuarta|quinta|sexta|s[eé]ptima|octava|novena|d[eé]cima|\d+[ªº]?))?)"
        r")\.?"
    )
    coincidencias = list(patron_articulo.finditer(texto))

    fragmentos: list[tuple[str, str]] = []

    if coincidencias:
        for i, match in enumerate(coincidencias):
            ref_bruta = re.sub(r"\s+", " ", (match.group(1) or match.group(2) or "").strip())
            if ref_bruta.lower().startswith("disposici"):
                art_str = ref_bruta[0].upper() + ref_bruta[1:]
            else:
                num_match = re.search(
                    r"(\d+)\s*(?:[ºª]|\.[ºª])?\s*(bis|ter|quater)?", ref_bruta, re.IGNORECASE
                )
                if num_match:
                    num_parte = num_match.group(1)
                    sufijo = f" {num_match.group(2).lower()}" if num_match.group(2) else ""
                    art_str = f"Artículo {num_parte}{sufijo}"
                else:
                    art_str = ref_bruta
            referencia = f"{nombre_tema} | {art_str}"

            inicio_contenido = match.end()
            fin_contenido = (
                coincidencias[i + 1].start()
                if i + 1 < len(coincidencias)
                else len(texto)
            )
            contenido_bruto = texto[inicio_contenido:fin_contenido]
            contenido = normalizar_espacios_y_saltos(contenido_bruto)

            if contenido:
                fragmentos.extend(_partir_fragmento_largo(referencia, contenido))
    else:
        texto_limpio = normalizar_espacios_y_saltos(texto)
        num_frag = 1

        # Si el apunte está estructurado en bloques temáticos cerrados con 'Idea clave:',
        # cortar preferentemente por cada bloque conceptual completo para no partir ideas a medias.
        texto_marcado = re.sub(
            r"(Idea clave:[^\n]*)(?:\n+|$)",
            r"\1\n<<<CORTE_BLOQUE>>>\n",
            texto_limpio,
        )
        bloques_idea = [
            b.strip() for b in texto_marcado.split("<<<CORTE_BLOQUE>>>") if b.strip()
        ]

        if len(bloques_idea) >= 2:
            for bloque in bloques_idea:
                if len(bloque) <= 2200:
                    fragmentos.append((f"{nombre_tema} | Fragmento {num_frag}", bloque))
                    num_frag += 1
                else:
                    inicio = 0
                    long_b = len(bloque)
                    while inicio < long_b:
                        fin = min(inicio + CHUNK_SIZE, long_b)
                        if fin < long_b:
                            ultimo_corte = max(
                                bloque.rfind(". ", inicio + CHUNK_SIZE // 2, fin),
                                bloque.rfind("\n", inicio + CHUNK_SIZE // 2, fin),
                            )
                            if ultimo_corte != -1:
                                fin = ultimo_corte + 1
                        trozo = bloque[inicio:fin].strip()
                        if trozo:
                            fragmentos.append((f"{nombre_tema} | Fragmento {num_frag}", trozo))
                            num_frag += 1
                        if fin >= long_b:
                            break
                        inicio = max(inicio + 1, fin - CHUNK_OVERLAP)
        else:
            inicio = 0
            longitud = len(texto_limpio)

            while inicio < longitud:
                fin = min(inicio + CHUNK_SIZE, longitud)
                if fin < longitud:
                    ultimo_corte = max(
                        texto_limpio.rfind(". ", inicio + CHUNK_SIZE // 2, fin),
                        texto_limpio.rfind("\n", inicio + CHUNK_SIZE // 2, fin),
                    )
                    if ultimo_corte != -1:
                        fin = ultimo_corte + 1

                fragmento = texto_limpio[inicio:fin].strip()
                if fragmento:
                    referencia = f"{nombre_tema} | Fragmento {num_frag}"
                    fragmentos.append((referencia, fragmento))
                    num_frag += 1

                if fin >= longitud:
                    break
                inicio = max(inicio + 1, fin - CHUNK_OVERLAP)

    return fragmentos


def guardar_en_sqlite_preservando_usos(
    todos_los_fragmentos: list[tuple[str, str]],
    db_path: str = DB_PATH,
) -> tuple[int, int]:
    """
    Actualiza `fragmentos` mediante UPSERT por `referencia` conservando intactos los `id`
    originales, `veces_usado` y `fallos_pendientes`, para no romper nunca las referencias
    de `banco_preguntas`, `fallos_usuario` ni `respuestas_usuarios`.
    """
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS fragmentos (
                id INTEGER PRIMARY KEY,
                referencia TEXT,
                contenido TEXT,
                veces_usado INTEGER DEFAULT 0,
                fallos_pendientes INTEGER DEFAULT 0
            )
            """
        )
        columnas = {
            info[1] for info in cursor.execute("PRAGMA table_info(fragmentos)").fetchall()
        }
        if "fallos_pendientes" not in columnas:
            cursor.execute(
                "ALTER TABLE fragmentos ADD COLUMN fallos_pendientes INTEGER DEFAULT 0"
            )

        cursor.execute("SELECT id, referencia FROM fragmentos")
        existentes_por_ref: dict[str, int] = {}
        for fid, ref_existente in cursor.fetchall():
            if ref_existente not in existentes_por_ref:
                existentes_por_ref[ref_existente] = fid

        nuevos = 0
        actualizados = 0
        ids_activos: set[int] = set()
        conteo_refs_lote: dict[str, int] = {}

        for referencia, contenido in todos_los_fragmentos:
            conteo_refs_lote[referencia] = conteo_refs_lote.get(referencia, 0) + 1
            num_oc = conteo_refs_lote[referencia]
            ref_unica = referencia if num_oc == 1 else f"{referencia} ({num_oc})"

            if ref_unica in existentes_por_ref:
                fid = existentes_por_ref[ref_unica]
                cursor.execute(
                    "UPDATE fragmentos SET contenido = ? WHERE id = ?",
                    (contenido, fid),
                )
                ids_activos.add(fid)
                actualizados += 1
            else:
                cursor.execute(
                    "INSERT INTO fragmentos (referencia, contenido, veces_usado, fallos_pendientes) VALUES (?, ?, 0, 0)",
                    (ref_unica, contenido),
                )
                fid = int(cursor.lastrowid)
                existentes_por_ref[ref_unica] = fid
                ids_activos.add(fid)
                nuevos += 1

        # Si algún artículo desapareció al actualizar un PDF, eliminarlo de `fragmentos` y `fallos_usuario`
        if ids_activos:
            placeholders = ",".join("?" for _ in ids_activos)
            cursor.execute(
                f"DELETE FROM fragmentos WHERE id NOT IN ({placeholders})",
                list(ids_activos),
            )
            try:
                cursor.execute(
                    f"DELETE FROM fallos_usuario WHERE fragmento_id NOT IN ({placeholders})",
                    list(ids_activos),
                )
            except sqlite3.OperationalError:
                pass

        conn.commit()

    return nuevos, actualizados


def generar_informe_inventario(db_path: str = DB_PATH) -> str:
    """Genera un informe detallado por cada tema con la lista exacta de artículos guardados."""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, referencia, veces_usado FROM fragmentos ORDER BY id ASC")
        filas = cursor.fetchall()

    por_tema: dict[str, list[tuple[int, str, int]]] = {}
    for fid, ref, veces in filas:
        if " | " in ref:
            tema, art = ref.split(" | ", 1)
        else:
            tema, art = "General", ref
        por_tema.setdefault(tema, []).append((fid, art, veces))

    lineas = [
        "=" * 76,
        f"  INVENTARIO DE ARTÍCULOS EN BASE DE DATOS ({len(filas)} FRAGMENTOS TOTALES)",
        "=" * 76,
    ]
    for tema, items in por_tema.items():
        lista_arts = [it[1].replace("Artículo ", "Art. ") for it in items]
        usados = sum(1 for it in items if it[2] > 0)
        lineas.append(f"\n📚 {tema} -> {len(items)} artículos (preguntados al menos 1 vez: {usados})")
        lineas.append("-" * 76)
        # Mostrar en filas de 8 artículos para lectura cómoda
        for i in range(0, len(lista_arts), 8):
            bloque = ", ".join(lista_arts[i : i + 8])
            lineas.append(f"   {bloque}")

    lineas.append("\n" + "=" * 76)
    informe = "\n".join(lineas)

    with open(INVENTARIO_PATH, "w", encoding="utf-8") as f:
        f.write(informe + "\n")

    return informe


def main() -> None:
    archivos_pdf = obtener_archivos_pdf()
    print(f"Archivos PDF detectados ({len(archivos_pdf)}): {', '.join(archivos_pdf)}\n")

    todos_los_fragmentos: list[tuple[str, str]] = []
    for ruta_pdf in archivos_pdf:
        nombre_tema = nombre_tema_desde_archivo(ruta_pdf)
        with pymupdf.open(ruta_pdf) as doc:
            texto_limpio = limpiar_texto_paginas(doc)
        fragmentos_pdf = dividir_en_fragmentos(texto_limpio, nombre_tema)
        print(f"  - {ruta_pdf} -> {len(fragmentos_pdf)} artículos detectados ({nombre_tema})")
        todos_los_fragmentos.extend(fragmentos_pdf)

    nuevos, conservados = guardar_en_sqlite_preservando_usos(todos_los_fragmentos, DB_PATH)

    print(
        f"\n✅ Base de datos '{DB_PATH}' actualizada: {len(todos_los_fragmentos)} artículos totales "
        f"({nuevos} nuevos añadidos, {conservados} ya existentes conservando su historial).\n"
    )

    informe = generar_informe_inventario(DB_PATH)
    print(informe)
    print(f"\n📄 Se ha guardado también este desglose completo en '{INVENTARIO_PATH}'.")


if __name__ == "__main__":
    main()
