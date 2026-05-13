import os
import sys
import json
import time
import urllib.request
from pathlib import Path

# Load env to get GEMINI_API_KEY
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

api_key = os.environ.get("ANTHROPIC_API_KEY")
if not api_key:
    print("ERRORE: ANTHROPIC_API_KEY non trovata nel file .env")
    sys.exit(1)

def main():
    if len(sys.argv) < 2:
        print("Uso: python translate_md.py <percorso/al/file.md>")
        sys.exit(1)

    input_path = Path(sys.argv[1])
    if not input_path.exists():
        print(f"ERRORE: File non trovato: {input_path}")
        sys.exit(1)

    # Crea un nuovo file con lo stesso nome ma suffisso _it
    output_path = input_path.parent / f"{input_path.stem}_it.md"
    
    with open(input_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # Dividiamo il file nei blocchi creati con ---
    sections = content.split('---')
    translated_sections = []

    system_instruction = """Sei un traduttore medico esperto in fisioterapia. 
Ti fornirò un blocco di testo in formato Markdown.
REGOLE CRITICHE:
1. Traduci solo il testo descrittivo, i titoli e il contenuto clinico in un italiano professionale.
2. NON tradurre e NON modificare assolutamente le righe che iniziano con '**Pagina:**', '**Immagine:**' o '**Figura:**'. Devono rimanere identiche.
3. Mantieni intatti i nomi dei file immagine (es. b3cce025a.png).
4. Mantieni la formattazione Markdown (titoli ##). Se il blocco inizia con '## Titolo', traduci il titolo mantenendo '## '.
5. Termini come 'Stemmer sign' o eponimi possono restare in inglese se comunemente usati in Italia, ma spiega brevemente tra parentesi se necessario."""

    model_name = 'claude-haiku-4-5-20251001' # Haiku è super veloce ed economico per bulk translation
    
    url = "https://api.anthropic.com/v1/messages"

    print(f"Inizio traduzione di {len(sections)} blocchi in {input_path.name} usando Anthropic (Claude)...")
    
    for i, section in enumerate(sections):
        if not section.strip():
            translated_sections.append(section)
            continue
            
        print(f"Traduzione blocco {i+1}/{len(sections)}...")
        
        full_prompt = f"{system_instruction}\n\nTESTO DA TRADURRE:\n{section}"
        
        payload = {
            "model": model_name,
            "max_tokens": 4000,
            "messages": [
                {"role": "user", "content": full_prompt}
            ]
        }
        
        data = json.dumps(payload).encode('utf-8')
        req = urllib.request.Request(url, data=data, headers={
            'Content-Type': 'application/json',
            'x-api-key': api_key,
            'anthropic-version': '2023-06-01'
        })
        
        max_retries = 5
        retry_delay = 5
        success = False
        
        for attempt in range(max_retries):
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    resp_data = json.loads(resp.read())
                    # Estrai il testo dalla risposta Anthropic
                    testo_tradotto = resp_data['content'][0]['text']
                    translated_sections.append(testo_tradotto.strip())
                    success = True
                    # Pausa preventiva per restare sotto il limite (50 req/minuto = 1 req ogni 1.2s)
                    time.sleep(1.5)
                    break
            except Exception as e:
                err_code = getattr(e, 'code', None)
                if err_code == 429:
                    print(f"  [Rate Limit] Raggiunto limite API (Tentativo {attempt+1}/{max_retries}). In pausa per {retry_delay} secondi...")
                    time.sleep(retry_delay)
                    retry_delay *= 2 # Backoff esponenziale
                else:
                    print(f"  [Errore] Impossibile tradurre blocco {i+1}: {e}")
                    try:
                        if hasattr(e, 'read'):
                            print("  [Dettagli Errore]:", e.read().decode())
                    except: pass
                    break # Se non è 429, esci dal ciclo e salta il blocco
                    
        if not success:
            print(f"  [Fallito] Blocco {i+1} mantenuto in inglese.")
            translated_sections.append(section.strip())
            
    # Ricomponi il file
    with open(output_path, 'w', encoding='utf-8') as f:
        f.write("\n\n---\n\n".join(translated_sections))
        
    print(f"\nTraduzione completata! Il file tradotto è stato salvato in:\n{output_path}")

if __name__ == "__main__":
    main()
