# SubEasy AI — MVP 0.1

A small cloud-based subtitle studio starter project. It includes:
- Browser video upload and preview
- Cloud transcription endpoint (OpenAI Whisper API)
- Thai/English/automatic language selection
- AI keyword emphasis suggestions (user approval required)
- Editable sentence-level subtitle text and timing
- SRT export

## Important MVP boundaries
- This first version exports SRT files. It does **not** yet burn styled subtitles into an MP4.
- Word-level timing is requested from the transcription API and attached to sentence segments where available. Sentence-level editing is the current UI.
- Smart Emphasis suggestions are proposals only; nothing is approved automatically.
- This is a development starter, not a public production service. Add authentication, per-user storage, rate limits, upload scanning, deletion policies, billing, and privacy/consent flows before accepting customer videos.

## Requirements
- Python 3.10+
- FFmpeg installed and available on PATH
- An OpenAI API key with access to audio transcription and chat completions

## Run locally

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

Set environment variables:

```bash
# macOS/Linux
export OPENAI_API_KEY="your_key"
export OPENAI_TEXT_MODEL="gpt-4o-mini"

# Windows PowerShell
$env:OPENAI_API_KEY="your_key"
$env:OPENAI_TEXT_MODEL="gpt-4o-mini"
```

Start the server:

```bash
uvicorn main:app --reload
```

Open http://127.0.0.1:8000

## API endpoints
- `GET /api/health`
- `POST /api/transcribe?language=auto|th|en` — multipart field `file`
- `POST /api/emphasis` — JSON `{ "language": "auto", "segments": [{"id":0,"text":"..."}] }`
- `POST /api/export-srt` — JSON `{ "segments": [{"start":0,"end":2,"text":"..."}] }`

## Next engineering milestones
1. Render approved emphasis styles into ASS subtitle tracks and burn them into video with FFmpeg.
2. Add job queue and object storage so long uploads do not hold an HTTP request open.
3. Add secure customer accounts, signed upload URLs, retention/deletion controls, and usage quotas.
4. Add real-time word-level editor and waveform.
5. Add billing and creator-friendly templates.
