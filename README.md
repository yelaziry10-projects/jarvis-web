# JARVIS — AI Personal Assistant

![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white) ![Flask](https://img.shields.io/badge/Flask-000000?logo=flask) ![JavaScript](https://img.shields.io/badge/JavaScript-F7DF1E?logo=javascript&logoColor=black) ![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)

JARVIS is a web-based AI personal assistant inspired by the fictional assistant from Iron Man. It combines large language model integration, voice interaction, persistent memory, and a browser-based interface.

## Features

- **AI conversation:** Groq-powered language model integration.
- **Persistent memory:** SQLite-backed storage and recall of user-provided information.
- **Voice input:** Audio transcription for spoken requests.
- **Voice output:** Text-to-speech responses using Edge TTS.
- **Web search:** Integration for retrieving online information.
- **Progressive Web App:** Web app manifest and service worker for a mobile-friendly experience.
- **Request limits:** Flask-Limiter integration and upload size restrictions.

## Technology Stack

| Component | Technology |
|---|---|
| Backend | Python, Flask |
| Frontend | HTML, CSS, JavaScript |
| AI inference | Groq API |
| Database | SQLite |
| Speech synthesis | Edge TTS |
| Audio processing | FFmpeg |
| Deployment | Render, Gunicorn |

## Architecture

```mermaid
flowchart TD
    A[Browser / PWA] --> B[Flask API]
    B --> C[Groq API]
    B --> D[SQLite Memory]
    B --> E[Audio Transcription]
    B --> F[Edge TTS]
    B --> G[Web Search]
```

## Getting Started

Clone the repository:

```bash
git clone https://github.com/yelaziry10-projects/jarvis-web.git
cd jarvis-web
python -m pip install -r requirements.txt
```

Obtain your own Groq API key and set it as an environment variable.

**Windows PowerShell:**

```powershell
$env:GROQ_API_KEY = "your-api-key"
python server.py
```

**macOS / Linux:**

```bash
export GROQ_API_KEY="your-api-key"
python server.py
```

Open the local address displayed by Flask in your browser.

## Repository Structure

```text
jarvis-web/
├── server.py              # Flask backend and assistant logic
├── index.html             # Web interface
├── manifest.webmanifest   # PWA configuration
├── service-worker.js      # Service worker
├── requirements.txt      # Python dependencies
└── .gitignore            # Local and sensitive file exclusions
```

## Security and Privacy

API credentials are supplied through environment variables. Local memory databases and environment files are excluded from version control.

JARVIS is currently a personal-use prototype. Its shared memory system does not provide per-user isolation or authentication. Run it locally or behind appropriate access controls; do not expose an instance containing personal information to the public.

## Project Goals

This project explores practical AI application development, including LLM integration, backend API design, persistent storage, speech processing, and web deployment.

Potential future improvements include authentication, isolated user memory, automated testing, and more advanced assistant capabilities.

## Disclaimer

This is an independent educational project and is not affiliated with Marvel or its rights holders.
