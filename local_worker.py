#!/usr/bin/env python3
"""
local_worker.py - Estrae esercizi (immagini + testo) da PDF fisioterapici digitali
Salva tutto in file locali (Markdown e immagini) invece di chiamare Directus.
"""

import sys
import uuid
import re
from pathlib import Path
import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageOps
from pypdf import PdfReader

CHUNK_SIZE = 50
MIN_IMAGE_PX = 120

# Paths
BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
IMAGES_DIR = DATA_DIR / "images"
MARKDOWN_DIR = DATA_DIR / "markdown"

IMAGES_DIR.mkdir(parents=True, exist_ok=True)
MARKDOWN_DIR.mkdir(parents=True, exist_ok=True)

def main():
    if len(sys.argv) < 2:
        print("Uso: python local_worker.py <pdf_path>")
        sys.exit(1)

    pdf_path = Path(sys.argv[1])
    if not pdf_path.exists():
        print(f"ERRORE: file non trovato: {pdf_path}")
        sys.exit(1)

    source_label = pdf_path.stem
    print(f"[worker] Elaborazione PDF: {pdf_path.name}")

    reader = PdfReader(str(pdf_path))
    total_pages = len(reader.pages)
    print(f"[worker] Pagine totali: {total_pages}")

    all_exercises = []

    for chunk_start in range(0, total_pages, CHUNK_SIZE):
        chunk_end = min(chunk_start + CHUNK_SIZE, total_pages)
        print(f"[worker] chunk {chunk_start + 1}–{chunk_end}/{total_pages}...")
        exercises = process_chunk(str(pdf_path), reader, chunk_start, chunk_end)
        all_exercises.extend(exercises)

    # Scrivi il file Markdown
    md_path = MARKDOWN_DIR / f"{source_label}.md"
    saved = 0
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(f"# Esercizi estratti da {source_label}\n\n")
        for ex in all_exercises:
            image_filename = ""
            if ex.get("image"):
                image_filename = f"{uuid.uuid4().hex}.png"
                img_path = IMAGES_DIR / image_filename
                ex["image"].save(img_path, format="PNG", optimize=True)
            
            f.write(f"## {ex['nome']}\n")
            f.write(f"**Pagina:** {ex['page_number']}\n")
            if image_filename:
                f.write(f"**Immagine:** {image_filename}\n")
            if ex.get("figure_number"):
                f.write(f"**Figura:** {ex['figure_number']}\n")
            f.write(f"\n{ex['descrizione']}\n\n---\n\n")
            saved += 1

    print(f"[worker] Completato: {saved} esercizi salvati in {md_path}")

def process_chunk(pdf_path, reader, start, end):
    exercises = []
    pdf = pdfium.PdfDocument(pdf_path)

    for idx in range(start, end):
        page = pdf[idx]
        page_num = idx + 1

        images = _extract_images_from_page(page)
        if not images:
            page.close()
            continue

        try:
            page_text = reader.pages[idx].extract_text() or ""
        except Exception:
            page_text = ""

        figure_refs = _extract_figure_refs(page_text)

        for i, img in enumerate(images):
            fig_num = figure_refs[i] if i < len(figure_refs) else (
                figure_refs[0] if figure_refs else None
            )
            
            nome, descrizione = _parse_caption(page_text, fig_num, page_num)
            
            exercises.append({
                "nome": nome,
                "page_number": page_num,
                "image": img,
                "descrizione": descrizione,
                "figure_number": fig_num,
            })
        page.close()

    pdf.close()
    return exercises

def _extract_images_from_page(page):
    images = []
    try:
        for obj in page.get_objects():
            if not isinstance(obj, pdfium.PdfImage):
                continue
            try:
                bitmap = obj.get_bitmap()
                img = bitmap.to_pil().convert("RGB")
                w, h = img.size
                if w < MIN_IMAGE_PX or h < MIN_IMAGE_PX:
                    continue
                arr = np.array(img)
                if arr.mean() < 40:
                    img = ImageOps.invert(img)
                images.append(img)
            except Exception as e:
                pass
    except Exception as e:
        pass
    return images

def _extract_figure_refs(text):
    # Cerca "Figure 1.6", "FIGURE 1.6", "Fig. 1.6", "fig 1.6a"
    pattern = r'[Ff][Ii][Gg](?:[Uu][Rr][Ee])?\.?\s*[\d]+[\-\.\d]*[a-zA-Z]?'
    refs = re.findall(pattern, text)
    # Rimuovi duplicati mantenendo l'ordine
    seen = set()
    return [x for x in refs if not (x in seen or seen.add(x))]

def _parse_caption(text, fig_num, page_num):
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if not lines:
        return f"Exercise (Page {page_num})", ""
        
    nome = ""
    descrizione_lines = []
    
    if fig_num:
        # Cerca la didascalia che contiene il numero della figura
        # es. "FIGURE 1.6 Knee extension."
        clean_fignum = fig_num.replace(".", "\.").replace(" ", "\s*")
        # Rimuoviamo il punto finale dal fignum se c'è per matchare meglio
        if clean_fignum.endswith("\."): clean_fignum = clean_fignum[:-2]
        
        caption_idx = -1
        for i, line in enumerate(lines):
            # Controlliamo se la linea contiene il numero figura (case insensitive)
            if re.search(clean_fignum, line, re.IGNORECASE):
                nome = line[:150] # Titolo = didascalia intera o quasi
                caption_idx = i
                break
                
        if caption_idx != -1:
            # Cattura il paragrafo successivo come descrizione
            for line in lines[caption_idx+1:caption_idx+8]:
                # Se incontriamo un'altra figura o un capitolo fermiamoci
                if re.match(r'^[Ff][Ii][Gg]|^[Cc][Hh][Aa][Pp]|^[Pp][Aa][Rr][Tt]', line):
                    break
                descrizione_lines.append(line)
            
            descrizione = " ".join(descrizione_lines)
            if not descrizione.strip():
                # Se non c'è descrizione sotto, proviamo a prendere qualche riga prima (potrebbe essere il testo che cita la figura)
                start_idx = max(0, caption_idx - 5)
                descrizione = " ".join(lines[start_idx:caption_idx])
                
            return nome, descrizione[:1500]

    # Fallback se non c'è didascalia o fig_num non trovato
    # Cerchiamo di evitare "CHAPTER 1" come titolo, cerchiamo una frase più sensata
    nome = lines[0][:120]
    for line in lines[:8]:
        if 5 < len(line) < 80 and not line.upper().startswith("CHAPTER") and not line.upper().startswith("PART"):
            nome = line[:120]
            break
            
    descrizione = " ".join(lines)[:1500]
    return f"{nome} (Page {page_num})", descrizione

if __name__ == "__main__":
    main()
