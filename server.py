import sqlite3
import re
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
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS memories (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )


def save_memory(key, value):
    with sqlite3.connect(MEMORY_DB) as conn:
        conn.execute(
            """
            INSERT INTO memories (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (
                key.lower().strip(),
                value.strip(),
                datetime.now().isoformat()
            )
        )


def delete_memory(key):
    with sqlite3.connect(MEMORY_DB) as conn:
        conn.execute(
            "DELETE FROM memories WHERE key = ?",
            (key.lower().strip(),)
        )


def get_memories():
    with sqlite3.connect(MEMORY_DB) as conn:
        rows = conn.execute(
            "SELECT key, value FROM memories ORDER BY key"
        ).fetchall()

    return {key: value for key, value in rows}


def clean_jarvis_reply(text):
    if not text:
        return ""

    # Remove common citation markers and raw links from web-generated replies.
    text = re.sub(r"【[^】]+】", "", text)
    text = re.sub(r"\[\d+\]", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)

    # Remove Sources / References sections if the model adds them.
    text = re.sub(
        r"\n+(Sources?|References?):.*$",
        "",
        text,
        flags=re.IGNORECASE | re.DOTALL
    )

    # Clean markdown formatting that sounds awkward through TTS.
    text = text.replace("**", "")
    text = text.replace("__", "")
    text = text.replace("`", "")

    # Collapse excessive whitespace.
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)

    return text.strip()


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
    return send_from_directory(".", "index.html")


@app.route("/manifest.webmanifest")
def manifest():
    return send_from_directory(".", "manifest.webmanifest")


@app.route("/service-worker.js")
def service_worker():
    return send_from_directory(".", "service-worker.js")


# =========================================================
# CHAT
# =========================================================

@app.route("/api/chat", methods=["POST"])
def chat():
    try:
        data = request.get_json(silent=True) or {}
        user_message = data.get("message", "").strip()

        if not user_message:
            return jsonify({
                "error": "Empty message"
            }), 400

        message_lower = user_message.lower().strip()

        # A punctuation-free version for simple command matching.
        message_key = re.sub(
            r"[^\w\s']",
            "",
            message_lower
        ).strip()


        # =================================================
        # MEMORY COMMANDS
        # =================================================

        if message_lower.startswith("remember that "):
            fact = user_message[len("remember that "):].strip()

            if " is " in fact:
                key, value = fact.split(" is ", 1)
                key = key.strip()
                value = value.strip()

                save_memory(key, value)

                return jsonify({
                    "reply": f"I'll remember that {key} is {value}."
                })

            return jsonify({
                "reply": (
                    "Please phrase it like: "
                    "'Remember that my favorite color is blue.'"
                )
            })


        if message_lower.startswith("forget that "):
            key = user_message[len("forget that "):].strip()

            delete_memory(key)

            return jsonify({
                "reply": f"I've forgotten {key}."
            })


        # =================================================
        # CURRENT DATE / TIME
        # =================================================

        today = datetime.now().strftime("%B %d, %Y")
        current_time = datetime.now().strftime("%I:%M %p").lstrip("0")


        # =================================================
        # CLEAN LOCAL DATE RESPONSES
        # =================================================

        date_questions = {
            "what's today's date",
            "whats today's date",
            "what is today's date",
            "what's the date",
            "whats the date",
            "what is the date",
            "today's date",
            "todays date",
            "what day is it",
            "what day is today",
            "tell me today's date",
            "tell me todays date"
        }

        if message_key in date_questions:
            return jsonify({
                "reply": f"Today is {today}."
            })


        # =================================================
        # CLEAN LOCAL TIME RESPONSES
        # =================================================

        time_questions = {
            "what time is it",
            "what's the time",
            "whats the time",
            "what is the time",
            "current time",
            "tell me the time"
        }

        if message_key in time_questions:
            return jsonify({
                "reply": f"It's {current_time}."
            })


        # =================================================
        # LOAD PERMANENT MEMORY
        # =================================================

        memories = get_memories()

        if memories:
            memory_text = "\n".join(
                f"- {key}: {value}"
                for key, value in memories.items()
            )
        else:
            memory_text = "No permanent memories have been stored yet."


        # =================================================
        # DETECT CURRENT / WEB QUESTIONS
        # =================================================

        current_keywords = [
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
            "online",
            "breaking news",
            "latest update",
            "latest updates"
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
The current local time is {current_time}.

Permanent memory about the user:
{memory_text}

RESPONSE STYLE:
- Be concise by default.
- For simple factual questions, answer in one short sentence.
- For news or current-information questions, answer in 2 to 4 short sentences maximum.
- Give the important answer first.
- Do not repeat the user's question.
- Do not add unnecessary introductions or conclusions.
- Do not describe your research process.
- Do not say that you searched the web.
- Do not mention sources unless the user explicitly asks for sources.
- Do not include a Sources or References section unless explicitly requested.
- Do not include URLs in normal responses.
- Do not include citation markers in normal responses.
- For yes-or-no questions, answer yes or no first.
- For date questions, only give the date.
- For time questions, only give the time.
- Avoid unnecessary markdown.
- Write naturally for text-to-speech.
- Sound like a calm, efficient personal assistant.

Use permanent memories naturally when relevant.
Do not bring up stored memories when they are unrelated.
If newer information conflicts with an old memory, prefer the newer information.

When current information is required and web access is available,
use current information while keeping the final answer concise and natural.
"""


        # =================================================
        # MODEL SELECTION
        # =================================================

        if needs_web:
            response = client.chat.completions.create(
                model="groq/compound-mini",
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
                max_completion_tokens=250,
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


        reply = clean_jarvis_reply(
            response.choices[0].message.content
        )

        if not reply:
            reply = "I couldn't generate a response."


        # =================================================
        # FALLBACK TO WEB IF NORMAL MODEL SEEMS OUTDATED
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
                for phrase in uncertainty_phrases
            )
        )


        if should_retry:
            response = client.chat.completions.create(
                model="groq/compound-mini",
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

            reply = clean_jarvis_reply(
                response.choices[0].message.content
            )

            if not reply:
                reply = "I couldn't generate a response."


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
                "error": "No audio file uploaded"
            }), 400

        audio_file = request.files["audio"]

        with tempfile.NamedTemporaryFile(
            delete=False,
            suffix=".webm"
        ) as temp:
            audio_file.save(temp.name)
            temp_path = temp.name

        with open(temp_path, "rb") as audio:
            transcription = client.audio.transcriptions.create(
                file=audio,
                model="whisper-large-v3-turbo"
            )

        return jsonify({
            "transcript": transcription.text
        })


    except Exception as e:
        return jsonify({
            "error": str(e)
        }), 500


    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)


# =========================================================
# TEXT TO SPEECH
# =========================================================

async def generate_tts(text, output_path):
    communicate = edge_tts.Communicate(
        text,
        "en-GB-RyanNeural",
        volume="+100%"
    )

    await communicate.save(output_path)


@app.route("/api/tts", methods=["POST"])
def tts():
    original_path = None

    try:
        data = request.get_json(silent=True) or {}
        text = data.get("text", "").strip()

        if not text:
            return jsonify({
                "error": "Empty text"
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

        boosted_path = original_path.replace(
            ".mp3",
            "_boosted.mp3"
        )

        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()

        subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-i",
                original_path,
                "-filter:a",
                "loudnorm=I=-10:TP=-0.3:LRA=7,volume=2.0",
                boosted_path
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )

        return send_file(
            boosted_path,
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
