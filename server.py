import os
import re
import io
import json
import base64
import urllib.request
from pathlib import Path
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pypdf import PdfReader
import pypdfium2 as pdfium

# ── Env ──────────────────────────────────────────────────────────────────────

def _load_env(path):
    p = Path(path)
    if p.exists():
        for line in p.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())

BASE_DIR = Path(__file__).parent
_load_env(BASE_DIR / ".env")

ANTHROPIC_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL = "claude-haiku-4-5-20251001"

# ── App Setup ─────────────────────────────────────────────────────────────────

app = FastAPI(title="Indicizer PDF")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_credentials=True,
    allow_methods=["*"], allow_headers=["*"],
)

DATA_DIR   = BASE_DIR / "data"
UPLOADS_DIR = DATA_DIR / "uploads"
TOC_DIR    = DATA_DIR / "toc"
TRANS_DIR  = DATA_DIR / "translations"
INDEX_DIR  = DATA_DIR / "index"      # Cache indice testuale pagine
PUBLIC_DIR = BASE_DIR / "public"

for d in [UPLOADS_DIR, TOC_DIR, TRANS_DIR, INDEX_DIR, PUBLIC_DIR]:
    d.mkdir(parents=True, exist_ok=True)

# ── Helpers ───────────────────────────────────────────────────────────────────

def _call_anthropic(prompt: str, max_tokens: int = 4000) -> str:
    """Chiama l'API Anthropic e restituisce il testo generato."""
    if not ANTHROPIC_KEY:
        raise RuntimeError("ANTHROPIC_API_KEY non configurata nel file .env")
    
    url = "https://api.anthropic.com/v1/messages"
    payload = {
        "model": ANTHROPIC_MODEL,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}]
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-api-key": ANTHROPIC_KEY,
            "anthropic-version": "2023-06-01"
        }
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        data = json.loads(resp.read())
        return data["content"][0]["text"].strip()


def _extract_outline(reader: PdfReader) -> list:
    """Estrae ricorsivamente il TOC nativo del PDF."""
    def _walk(items, level=0):
        result = []
        for item in items:
            if isinstance(item, list):
                # Lista annidata = figli del nodo precedente
                if result:
                    result[-1]["children"] = _walk(item, level + 1)
            else:
                try:
                    page_num = reader.get_destination_page_number(item) + 1
                except Exception:
                    page_num = None
                result.append({
                    "title": item.title.strip(),
                    "page": page_num,
                    "level": level,
                    "children": []
                })
        return result

    if not reader.outline:
        return []
    return _walk(reader.outline)


def _translate_toc(toc: list) -> list:
    """Traduce i titoli dell'intero TOC in un'unica chiamata ad Anthropic."""
    # Appiattisci tutto per una singola chiamata
    flat_titles = []
    def _collect(nodes):
        for n in nodes:
            flat_titles.append(n["title"])
            _collect(n.get("children", []))
    _collect(toc)

    if not flat_titles:
        return toc

    numbered = "\n".join(f"{i+1}. {t}" for i, t in enumerate(flat_titles))
    prompt = f"""Traduci questi titoli di un manuale professionale dall'inglese all'italiano.
REGOLE TASSATIVE:
- Restituisci SOLO una lista numerata identica al formato originale (es: "1. Titolo tradotto").
- NON aggiungere spiegazioni, note o testo extra.
- Mantieni i numeri progressivi esatti.
- Conserva la terminologia tecnica specialistica (termini anatomici, clinici).
- Non tradurre acronimi o nomi propri.

TITOLI DA TRADURRE:
{numbered}"""

    try:
        response = _call_anthropic(prompt, max_tokens=6000)
        translated_list = []
        for line in response.strip().split("\n"):
            m = re.match(r"^\d+\.\s+(.+)$", line.strip())
            if m:
                translated_list.append(m.group(1).strip())
        
        if len(translated_list) != len(flat_titles):
            print(f"[toc] Attenzione: titoli originali {len(flat_titles)}, tradotti {len(translated_list)}. Uso originali come fallback.")
            return toc
        
        # Reinietta le traduzioni nella struttura ad albero
        idx = 0
        def _inject(nodes):
            nonlocal idx
            for n in nodes:
                if idx < len(translated_list):
                    n["title_it"] = translated_list[idx]
                    idx += 1
                _inject(n.get("children", []))
        _inject(toc)
        return toc

    except Exception as e:
        print(f"[toc] Errore traduzione TOC: {e}")
        # Fallback: usa il titolo originale anche per _it
        def _set_original(nodes):
            for n in nodes:
                n["title_it"] = n["title"]
                _set_original(n.get("children", []))
        _set_original(toc)
        return toc


def _render_page_image(pdf_path: Path, page_num: int, scale: float = 2.0) -> str:
    """Renderizza una pagina PDF come immagine PNG e la restituisce in base64."""
    pdf = pdfium.PdfDocument(str(pdf_path))
    page = pdf[page_num - 1]
    bitmap = page.render(scale=scale)
    pil_img = bitmap.to_pil()
    page.close()
    pdf.close()

    buf = io.BytesIO()
    pil_img.save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode("utf-8")


# ── API Endpoints ─────────────────────────────────────────────────────────────

@app.post("/api/upload")
async def upload_pdf(file: UploadFile = File(...)):
    """Carica un PDF, estrae l'indice nativo e lo traduce."""
    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Devi caricare un file PDF.")
    
    file_path = UPLOADS_DIR / file.filename
    content = await file.read()
    with open(file_path, "wb") as f:
        f.write(content)

    print(f"[upload] Salvato: {file_path} ({len(content)//1024} KB)")

    # Estrai indice nativo
    try:
        reader = PdfReader(str(file_path))
        total_pages = len(reader.pages)
        print(f"[upload] Pagine totali: {total_pages}")
        
        toc = _extract_outline(reader)
        has_toc = len(toc) > 0
        print(f"[upload] Voci TOC trovate: {sum(1 for _ in (lambda n: n)([toc]))}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Errore lettura PDF: {e}")

    if not has_toc:
        return {
            "status": "no_toc",
            "filename": file.filename,
            "total_pages": total_pages,
            "message": "Questo PDF non contiene un indice nativo (bookmarks). Prova a navigare le pagine manualmente."
        }

    # Traduzione TOC
    print("[upload] Avvio traduzione TOC...")
    toc = _translate_toc(toc)

    # Salva il JSON del TOC tradotto
    toc_path = TOC_DIR / f"{Path(file.filename).stem}.json"
    with open(toc_path, "w", encoding="utf-8") as f:
        json.dump({"filename": file.filename, "total_pages": total_pages, "toc": toc}, f, ensure_ascii=False, indent=2)
    
    print(f"[upload] TOC salvato in: {toc_path}")

    return {
        "status": "ok",
        "filename": file.filename,
        "total_pages": total_pages,
        "toc": toc
    }


@app.get("/api/sources")
async def get_sources():
    """Restituisce tutti i PDF già processati con i loro TOC."""
    sources = []
    for toc_file in sorted(TOC_DIR.glob("*.json")):
        try:
            with open(toc_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            sources.append({
                "stem": toc_file.stem,
                "filename": data.get("filename", toc_file.stem + ".pdf"),
                "total_pages": data.get("total_pages", 0),
                "toc_entries": _count_toc(data.get("toc", []))
            })
        except Exception:
            pass
    return {"sources": sources}


def _count_toc(nodes: list) -> int:
    count = len(nodes)
    for n in nodes:
        count += _count_toc(n.get("children", []))
    return count


@app.get("/api/toc/{stem}")
async def get_toc(stem: str):
    """Restituisce il TOC di un PDF già processato."""
    toc_path = TOC_DIR / f"{stem}.json"
    if not toc_path.exists():
        raise HTTPException(status_code=404, detail="TOC non trovato. Carica prima il PDF.")
    with open(toc_path, "r", encoding="utf-8") as f:
        return json.load(f)


def _resolve_pdf(stem: str) -> Path:
    """Trova il file PDF dato il suo stem."""
    pdf_path = UPLOADS_DIR / f"{stem}.pdf"
    if pdf_path.exists():
        return pdf_path
    for m in UPLOADS_DIR.glob("*.pdf"):
        if m.stem == stem:
            return m
    raise HTTPException(status_code=404, detail="PDF originale non trovato.")


@app.get("/api/page/{stem}/{page_num}")
async def get_page_image(stem: str, page_num: int):
    """
    Restituisce SOLO l'immagine della pagina (veloce, nessuna traduzione).
    """
    pdf_path = _resolve_pdf(stem)
    reader = PdfReader(str(pdf_path))
    total_pages = len(reader.pages)

    if page_num < 1 or page_num > total_pages:
        raise HTTPException(status_code=400, detail=f"Pagina non valida. Il PDF ha {total_pages} pagine.")

    try:
        img_b64 = _render_page_image(pdf_path, page_num, scale=2.0)
    except Exception as e:
        img_b64 = None
        print(f"[page] Errore rendering pagina {page_num}: {e}")

    return {
        "page_num": page_num,
        "total_pages": total_pages,
        "image_b64": img_b64,
    }


@app.get("/api/translate/{stem}/{page_num}")
async def translate_page(stem: str, page_num: int):
    """
    Traduce on-demand una singola pagina.
    La traduzione viene salvata su disco: se la pagina è già stata tradotta,
    viene restituita istantaneamente senza consumare token.
    """
    pdf_path = _resolve_pdf(stem)
    reader = PdfReader(str(pdf_path))
    total_pages = len(reader.pages)

    if page_num < 1 or page_num > total_pages:
        raise HTTPException(status_code=400, detail="Pagina non valida.")

    # ── Controlla cache ──────────────────────────────────────────────────────
    cache_dir = TRANS_DIR / stem
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"page_{page_num}.json"

    if cache_file.exists():
        print(f"[translate] Cache HIT: {stem}/p{page_num}")
        with open(cache_file, "r", encoding="utf-8") as f:
            return json.load(f)

    # ── Estrai testo grezzo ──────────────────────────────────────────────────
    try:
        raw_text = reader.pages[page_num - 1].extract_text() or ""
    except Exception:
        raw_text = ""

    if not raw_text.strip():
        result = {"text_it": "", "text_en": "", "cached": False,
                  "note": "Nessun testo estraibile (pagina con solo immagini)."}
        return result

    if not ANTHROPIC_KEY:
        result = {"text_it": raw_text, "text_en": raw_text, "cached": False,
                  "note": "ANTHROPIC_API_KEY non configurata – testo originale."}
        return result

    # ── Chiama Anthropic ─────────────────────────────────────────────────────
    try:
        translated = _call_anthropic(
            "Traduci in italiano professionale il seguente testo da un manuale specialistico.\n"
            "Regole:\n"
            "- Mantieni la terminologia tecnica/anatomica.\n"
            "- Usa la formattazione Markdown: **grassetto** per termini chiave, "
            "## per titoli di sezione, - per liste puntate.\n"
            "- NON aggiungere commenti o note, solo il testo tradotto.\n\n"
            f"{raw_text}",
            max_tokens=3000
        )
    except Exception as e:
        print(f"[translate] Errore Anthropic: {e}")
        raise HTTPException(status_code=500, detail=f"Errore traduzione: {e}")

    result = {"text_it": translated, "text_en": raw_text, "cached": False}

    # ── Salva cache ──────────────────────────────────────────────────────────
    with open(cache_file, "w", encoding="utf-8") as f:
        json.dump({**result, "cached": True}, f, ensure_ascii=False, indent=2)
    print(f"[translate] Salvata cache: {cache_file}")

    return result


def _build_or_load_index(stem: str, pdf_path: Path) -> dict:
    """
    Costruisce (o carica da cache) un indice {page_num: text} del PDF.
    Per PDF grandi la prima costruzione può richiedere 10-30s, poi è istantanea.
    """
    index_file = INDEX_DIR / f"{stem}.json"
    if index_file.exists():
        with open(index_file, "r", encoding="utf-8") as f:
            return json.load(f)

    print(f"[search] Costruzione indice per {stem}...")
    reader = PdfReader(str(pdf_path))
    index = {}
    for i, page in enumerate(reader.pages):
        try:
            text = page.extract_text() or ""
            if text.strip():
                index[str(i + 1)] = text
        except Exception:
            pass

    with open(index_file, "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False)
    print(f"[search] Indice salvato: {len(index)} pagine con testo.")
    return index


@app.get("/api/search/{stem}")
async def search_in_pdf(stem: str, q: str):
    """
    Cerca nel PDF:
    1. Traduce la query italiana in parole chiave inglesi via Anthropic.
    2. Cerca nel testo di ogni pagina (indice su disco, zero re-parsing).
    3. Restituisce le pagine più rilevanti con snippet.
    """
    if not q.strip():
        raise HTTPException(status_code=400, detail="Query vuota.")

    pdf_path = _resolve_pdf(stem)

    # ── Traduci query IT → EN ──────────────────────────────────────────────
    en_keywords = []
    if ANTHROPIC_KEY:
        try:
            kw_response = _call_anthropic(
                f"Traduci in inglese questa query di ricerca medica/tecnica: \"{q}\"\n"
                "Restituisci SOLO una lista JSON di 3-5 parole chiave inglesi rilevanti, "
                "includendo sinonimi tecnici. Es: [\"knee pain\", \"patella\", \"chondromalacia\"]\n"
                "SOLO il JSON, nessun altro testo.",
                max_tokens=150
            )
            # Estrai array JSON dalla risposta
            m = re.search(r'\[.*?\]', kw_response, re.DOTALL)
            if m:
                parsed = json.loads(m.group(0))
                en_keywords = [str(k).lower().strip() for k in parsed if k]
        except Exception as e:
            print(f"[search] Errore traduzione query: {e}")

    # Fallback: usa la query originale
    if not en_keywords:
        en_keywords = [q.lower().strip()]

    print(f"[search] Query: '{q}' → Keywords EN: {en_keywords}")

    # ── Carica/costruisci indice ───────────────────────────────────────────
    index = _build_or_load_index(stem, pdf_path)

    # ── Ricerca con scoring ────────────────────────────────────────────────
    results = []
    for page_str, text in index.items():
        text_lower = text.lower()
        score = 0
        matched_kws = []
        for kw in en_keywords:
            count = text_lower.count(kw)
            if count > 0:
                score += count
                matched_kws.append(kw)

        if score > 0:
            # Estrai uno snippet attorno alla prima occorrenza
            first_kw = matched_kws[0]
            pos = text_lower.find(first_kw)
            start = max(0, pos - 80)
            end = min(len(text), pos + 200)
            snippet = text[start:end].replace("\n", " ").strip()
            if start > 0:
                snippet = "..." + snippet
            if end < len(text):
                snippet = snippet + "..."

            results.append({
                "page": int(page_str),
                "score": score,
                "snippet": snippet,
                "keywords_found": matched_kws
            })

    # Ordina per score decrescente, max 20 risultati
    results.sort(key=lambda x: x["score"], reverse=True)
    results = results[:20]

    return {
        "query_it": q,
        "keywords_en": en_keywords,
        "results": results,
        "total": len(results)
    }


# ── Static frontend (last!) ────────────────────────────────────────────────────
app.mount("/", StaticFiles(directory=str(PUBLIC_DIR), html=True), name="public")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
