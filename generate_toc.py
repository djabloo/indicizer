import os
import re
import json
import argparse
from pathlib import Path
import pypdfium2 as pdfium

BASE_DIR = Path(__file__).parent
UPLOADS_DIR = BASE_DIR / "data" / "uploads"
TOC_DIR = BASE_DIR / "data" / "toc"

TOC_DIR.mkdir(parents=True, exist_ok=True)

def generate_toc(pdf_name):
    pdf_path = UPLOADS_DIR / pdf_name
    if not pdf_path.exists():
        print(f"Errore: File {pdf_path} non trovato.")
        return
        
    print(f"Scansione del PDF {pdf_name} per estrarre l'Indice (Capitoli e Parti)...")
    pdf = pdfium.PdfDocument(str(pdf_path))
    
    # Regex per catturare le intestazioni correnti (Parts e Chapters)
    pat = re.compile(r'^(PART\s+[IVX]+[^\n]*|Chapter\s+\d+[^\n]*)', re.IGNORECASE)
    
    toc_mapping = {}
    current_part = "Nessuna Parte"
    current_chapter = "Nessun Capitolo"
    
    for i in range(len(pdf)):
        # Leggiamo solo le prime righe per intercettare l'intestazione
        text = pdf[i].get_textpage().get_text_range()
        lines = text.split('\n')[:15]
        
        for line in lines:
            line = line.strip()
            m = pat.match(line)
            if m:
                # Pulisce i numeri di pagina stampati alla fine della riga
                t = m.group(1).strip()
                t = re.sub(r'\s+\d+$', '', t).strip() # rimuove numeri alla fine
                
                if t.upper().startswith('PART'):
                    current_part = t
                if t.upper().startswith('CHAPTER'):
                    current_chapter = t
                    
        # Salviamo la pagina assoluta (1-indexed per matchare il markdown)
        toc_mapping[str(i + 1)] = {
            "part": current_part,
            "chapter": current_chapter
        }
        
    source_name = pdf_path.stem
    out_file = TOC_DIR / f"{source_name}.json"
    
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(toc_mapping, f, indent=2, ensure_ascii=False)
        
    print(f"Mappa Indice generata con successo: {out_file}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("pdf_name", help="Nome del file PDF (es. manual.pdf)")
    args = parser.parse_args()
    generate_toc(args.pdf_name)
