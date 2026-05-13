# Indicizer PDF

A FastAPI tool that extracts and indexes content from PDF documents, enabling semantic search with AI-powered keyword extraction and translation support.

## Features

- Upload PDF documents for automatic indexing
- AI-powered content extraction and search (Claude / Anthropic)
- Markdown extraction with images and page references
- TOC (Table of Contents) generation
- Italian translation of extracted content
- Fast local full-text search with keyword scoring

## Setup

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.example .env
# Edit .env and fill in your API keys
```

Required keys:
- `ANTHROPIC_API_KEY` — for content extraction, search, and translation (Claude)
- `OPENAI_API_KEY` — (optional) for keyword extraction
- `GEMINI_API_KEY` — (optional)
- `XAI_API_KEY` — (optional)

### 3. Run the server

```bash
uvicorn server:app --host 0.0.0.0 --port 5010
```

The UI will be available at `http://localhost:5010`

## Project Structure

```
indicizer-pdf/
├── server.py          # FastAPI app — upload, index, search endpoints
├── local_worker.py    # PDF → Markdown + images extractor
├── translate_md.py    # Bulk Italian translation via Claude
├── generate_toc.py    # TOC extractor from PDF
├── public/            # Frontend UI (static HTML)
├── requirements.txt
├── .env.example       # Environment variables template
└── data/              # Created at runtime (gitignored)
    ├── uploads/       # Uploaded PDFs
    ├── images/        # Extracted images
    ├── markdown/      # Extracted markdown per document
    ├── toc/           # TOC JSON per document
    ├── index/         # Search index files
    └── translations/  # Translated markdown files
```

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/upload` | Upload a PDF file |
| GET | `/api/sources` | List available indexed documents |
| POST | `/api/search` | Search content by query |
| POST | `/api/translate/{source}` | Trigger Italian translation |
| GET | `/api/page/{source}/{page_num}` | Get full page text + images |
