
import sqlite3
from datetime import datetime
from flask import Flask, request, jsonify, send_from_directory, send_file
from groq import Groq
import edge_tts
import tempfile
import asyncio
import os
import subprocess
import imageio_ffmpeg
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address


# =========================================================
# PERMANENT MEMORY
# =========================================================

MEMORY_DB = "jarvis_memory.db"


def init_memory():
    with sqlite3.connect(MEMORY_DB) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS memories (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)


def save_memory(key, value):
    with sqlite3.connect(MEMORY_DB) as conn:
        conn.execute("""
            INSERT INTO memories (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
        """, (
            key.lower().strip(),
            value.strip(),
            datetime.now().isoformat()
        ))


def get_memories():
    with sqlite3.connect(MEMORY_DB) as conn:
        rows = conn.execute(
            "SELECT key, value FROM memories ORDER BY key"
        ).fetchall()

    return {
        key: value
        for key, value in rows
    }


init_memory()


# =========================================================
# FLASK SETUP
# =========================================================

app = Flask(__name__)

app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024

limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[
        "200 per day",
        "50 per hour"
    ]
)


client = Groq(
    api_key=os.environ.get("GROQ_API_KEY")
)


# =========================================================
# STATIC FILES
# =========================================================

@app.route("/")
def home():
    return send_from_directory(
        ".",
        "index.html"
    )


@app.route("/manifest.webmanifest")
def manifest():
    return send_from_directory(
        ".",
        "manifest.webmanifest"
    )


@app.route("/service-worker.js")
def service_worker():
    return send_from_directory(
        ".",
        "service-worker.js"
    )


# =========================================================
# CHAT
# =========================================================

@app.route("/api/chat", methods=["POST"])
def chat():
    try:
        data = request.get_json(silent=True) or {}

        user_message = data.get(
            "message",
            ""
        ).strip()

        if not user_message:
            return jsonify({
                "error": "Empty message"
            }), 400


        # =================================================
        # MEMORY COMMANDS
        # =================================================

        message_lower = user_message.lower()


        if message_lower.startswith("remember that "):
            fact = user_message[
                len("remember that "):
            ].strip()

            if " is " in fact:
                key, value = fact.split(
                    " is ",
                    1
                )

                key = key.strip()
                value = value.strip()

                save_memory(
                    key,
                    value
                )

                return jsonify({
                    "reply":
                        f"I'll remember that "
                        f"{key} is {value}."
                })

            return jsonify({
                "reply":
                    "Please phrase memories like: "
                    "'Remember that my favorite color is blue.'"
            })


        if message_lower.startswith("forget that "):
            key = user_message[
                len("forget that "):
            ].strip().lower()

            with sqlite3.connect(MEMORY_DB) as conn:
                conn.execute(
                    "DELETE FROM memories WHERE key = ?",
                    (key,)
                )

            return jsonify({
                "reply":
                    f"I've forgotten {key}."
            })


        # =================================================
        # LOAD MEMORY
        # =================================================

        memories = get_memories()

        if memories:
            memory_text = "\n".join(
                f"- {key}: {value}"
                for key, value
                in memories.items()
            )
        else:
            memory_text = (
                "No permanent memories "
                "have been stored yet."
            )


        # =================================================
        # CURRENT DATE
        # =================================================

        today = datetime.now().strftime(
            "%B %d, %Y"
        )


        # =================================================
        # DETECT CURRENT / WEB QUESTIONS
        # =================================================

        current_keywords = [
            "today",
            "right now",
            "currently",
            "current",
            "latest",
            "recent",
            "recently",
            "this week",
            "this month",
            "this year",
            "2024",
            "2025",
            "2026",
            "news",
            "weather",
            "yesterday",
            "tomorrow",
            "last night",
            "who won",
            "release date",
            "released",
            "search the web",
            "search online",
            "look up",
            "online"
        ]

        needs_web = any(
            keyword in message_lower
            for keyword in current_keywords
        )


        # =================================================
        # SYSTEM PROMPT
        # =================================================

        system_prompt = f"""
You are JARVIS, Yousuf's personal AI assistant.

Today's date is {today}.

Permanent memory about the user:
{memory_text}

Use these memories naturally when relevant.

Do not repeatedly mention stored memories unless
they are useful for answering the user's question.

If the user gives newer information that conflicts
with an old memory, prefer the newer information.

Respond clearly, naturally, conversationally,
and concisely.

Do not read formatting symbols, citation markers,
asterisks, brackets, or other unnecessary
punctuation aloud.

For questions involving current events,
recent releases, movies, games, software,
politics, news, prices, or information that
may have changed recently, use current web
information when web access is available.
"""


        # =================================================
        # CHOOSE MODEL
        # =================================================

        if needs_web:
            response = client.chat.completions.create(
                model="groq/compound",
                messages=[
                    {
                        "role": "system",
                        "content": system_prompt
                    },
                    {
                        "role": "user",
                        "content": user_message
                    }
                ]
            )

        else:
            response = client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                messages=[
                    {
                        "role": "system",
                        "content": system_prompt
                    },
                    {
                        "role": "user",
                        "content": user_message
                    }
                ]
            )


        reply = (
            response
            .choices[0]
            .message
            .content
        )


        # =================================================
        # FALLBACK TO WEB IF MODEL SEEMS OUTDATED
        # =================================================

        uncertainty_phrases = [
            "doesn't exist",
            "does not exist",
            "i'm not aware",
            "i am not aware",
            "i don't have information",
            "i do not have information",
            "i can't confirm",
            "i cannot confirm",
            "knowledge cutoff",
            "as of my knowledge cutoff",
            "hasn't been announced",
            "has not been announced"
        ]


        should_retry = (
            not needs_web
            and any(
                phrase in reply.lower()
                for phrase
                in uncertainty_phrases
            )
        )


        if should_retry:
            response = client.chat.completions.create(
                model="groq/compound",
                messages=[
                    {
                        "role": "system",
                        "content": system_prompt
                    },
                    {
                        "role": "user",
                        "content": user_message
                    }
                ]
            )

            reply = (
                response
                .choices[0]
                .message
                .content
            )


        return jsonify({
            "reply": reply
        })


    except Exception as e:
        return jsonify({
            "error": str(e)
        }), 500


# =========================================================
# SPEECH TO TEXT
# =========================================================

@app.route("/api/transcribe", methods=["POST"])
def transcribe_audio():
    temp_path = None

    try:
        if "audio" not in request.files:
            return jsonify({
                "error":
                    "No audio file uploaded"
            }), 400


        audio_file = request.files[
            "audio"
        ]


        with tempfile.NamedTemporaryFile(
            delete=False,
            suffix=".webm"
        ) as temp:

            audio_file.save(
                temp.name
            )

            temp_path = temp.name


        with open(
            temp_path,
            "rb"
        ) as audio:

            transcription = (
                client
                .audio
                .transcriptions
                .create(
                    file=audio,
                    model=(
                        "whisper-large-v3-turbo"
                    )
                )
            )


        return jsonify({
            "transcript":
                transcription.text
        })


    except Exception as e:
        return jsonify({
            "error": str(e)
        }), 500


    finally:
        if (
            temp_path
            and os.path.exists(
                temp_path
            )
        ):
            os.remove(
                temp_path
            )


# =========================================================
# TEXT TO SPEECH
# =========================================================

async def generate_tts(
    text,
    output_path
):
    communicate = edge_tts.Communicate(
        text,
        "en-GB-RyanNeural",
        volume="+100%"
    )

    await communicate.save(
        output_path
    )


@app.route("/api/tts", methods=["POST"])
def tts():
    output_path = None
    original_path = None

    try:
        data = request.get_json(
            silent=True
        ) or {}

        text = data.get(
            "text",
            ""
        ).strip()


        if not text:
            return jsonify({
                "error":
                    "Empty text"
            }), 400


        temp = tempfile.NamedTemporaryFile(
            delete=False,
            suffix=".mp3"
        )

        original_path = temp.name
        temp.close()


        asyncio.run(
            generate_tts(
                text,
                original_path
            )
        )


        boosted_path = (
            original_path
            .replace(
                ".mp3",
                "_boosted.mp3"
            )
        )


        ffmpeg_exe = (
            imageio_ffmpeg
            .get_ffmpeg_exe()
        )


        subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-i",
                original_path,
                "-filter:a",
                (
                    "loudnorm="
                    "I=-10:"
                    "TP=-0.3:"
                    "LRA=7,"
                    "volume=2.0"
                ),
                boosted_path
            ],
            check=True,
            stdout=(
                subprocess.DEVNULL
            ),
            stderr=(
                subprocess.DEVNULL
            )
        )


        output_path = boosted_path


        return send_file(
            output_path,
            mimetype="audio/mpeg"
        )


    except Exception as e:
        return jsonify({
            "error": str(e)
        }), 500


# =========================================================
# START SERVER
# =========================================================

if __name__ == "__main__":
    port = int(
        os.environ.get(
            "PORT",
            5000
        )
    )

    app.run(
        host="0.0.0.0",
        port=port,
        debug=False
    )

