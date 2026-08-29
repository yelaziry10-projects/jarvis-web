import os
import re
import sqlite3
import tempfile
import asyncio
import subprocess
from datetime import datetime

from flask import Flask, request, jsonify, send_from_directory, send_file
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from groq import Groq
import edge_tts
import imageio_ffmpeg


# =========================================================
# CONFIG
# =========================================================

MEMORY_DB = "jarvis_memory.db"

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

GROQ_API_KEY = os.environ.get("GROQ_API_KEY")

if not GROQ_API_KEY:
    raise RuntimeError(
        "GROQ_API_KEY is not set. "
        "Set your Groq API key before starting JARVIS."
    )

client = Groq(api_key=GROQ_API_KEY)


# =========================================================
# MEMORY DATABASE
# =========================================================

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


def normalize_memory_key(key):
    key = key.strip().lower()

    if key.startswith("my "):
        key = key[3:]

    aliases = {
        "date of birth": "birthday",
        "birth date": "birthday",
        "dob": "birthday",
        "favourite game": "favorite game",
        "favourite movie": "favorite movie",
        "favourite color": "favorite color",
    }

    return aliases.get(key, key)


def save_memory(key, value):
    key = normalize_memory_key(key)

    value = value.strip().rstrip(".!?")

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
                key,
                value,
                datetime.now().isoformat()
            )
        )


def get_memory(key):
    key = normalize_memory_key(key)

    with sqlite3.connect(MEMORY_DB) as conn:
        row = conn.execute(
            """
            SELECT value
            FROM memories
            WHERE key = ?
            """,
            (key,)
        ).fetchone()

    if row:
        return row[0]

    return None


def get_all_memories():
    with sqlite3.connect(MEMORY_DB) as conn:
        rows = conn.execute(
            """
            SELECT key, value
            FROM memories
            ORDER BY key
            """
        ).fetchall()

    return {
        key: value
        for key, value in rows
    }


def delete_memory(key):
    key = normalize_memory_key(key)

    with sqlite3.connect(MEMORY_DB) as conn:
        conn.execute(
            """
            DELETE FROM memories
            WHERE key = ?
            """,
            (key,)
        )


# =========================================================
# BIRTHDAY / AGE
# =========================================================

def calculate_age_from_birthday(birthday_text):
    formats = [
        "%B %d, %Y",
        "%B %d %Y",
        "%b %d, %Y",
        "%b %d %Y",
        "%m/%d/%Y",
        "%m-%d-%Y"
    ]

    birthday = None

    for fmt in formats:
        try:
            birthday = datetime.strptime(
                birthday_text,
                fmt
            ).date()
            break

        except ValueError:
            continue

    if birthday is None:
        return None

    today = datetime.now().date()

    age = today.year - birthday.year

    if (today.month, today.day) < (
        birthday.month,
        birthday.day
    ):
        age -= 1

    return age


# =========================================================
# AUTOMATIC MEMORY DETECTION
# =========================================================

def auto_save_personal_memory(message):
    text = message.strip()

    patterns = [
        # NAME
        (
            r"\bmy name is\s+(.+?)(?:[.!?]|$)",
            "name"
        ),

        # BIRTHDAY / DOB
        (
            r"\bmy birthday is\s+(.+?)(?:[.!?]|$)",
            "birthday"
        ),
        (
            r"\bmy date of birth is\s+(.+?)(?:[.!?]|$)",
            "birthday"
        ),
        (
            r"\bmy dob is\s+(.+?)(?:[.!?]|$)",
            "birthday"
        ),
        (
            r"\bi was born on\s+(.+?)(?:[.!?]|$)",
            "birthday"
        ),

        # AGE
        # Handles:
        # "I am 19 years old"
        # "I'm 19 years old"
        # "Im 19 years old"
        # "I'm 19 years old can you remember that?"
        # "im 19 can u remember that?"
        (
            r"\b(?:i am|i'm|im)\s+(\d{1,3})\s*(?:years?\s*old)?\b",
            "age"
        ),

        # FAVORITE GAME
        (
            r"\bmy favorite game is\s+(.+?)(?:[.!?]|$)",
            "favorite game"
        ),
        (
            r"\bmy favourite game is\s+(.+?)(?:[.!?]|$)",
            "favorite game"
        ),

        # FAVORITE MOVIE
        (
            r"\bmy favorite movie is\s+(.+?)(?:[.!?]|$)",
            "favorite movie"
        ),
        (
            r"\bmy favourite movie is\s+(.+?)(?:[.!?]|$)",
            "favorite movie"
        ),

        # FAVORITE COLOR
        (
            r"\bmy favorite color is\s+(.+?)(?:[.!?]|$)",
            "favorite color"
        ),
        (
            r"\bmy favourite color is\s+(.+?)(?:[.!?]|$)",
            "favorite color"
        ),

        # SCHOOL
        (
            r"\bmy school is\s+(.+?)(?:[.!?]|$)",
            "school"
        ),

        # MAJOR
        (
            r"\bmy major is\s+(.+?)(?:[.!?]|$)",
            "major"
        )
    ]

    for pattern, key in patterns:
        match = re.search(
            pattern,
            text,
            flags=re.IGNORECASE
        )

        if match:
            value = (
                match.group(1)
                .strip()
                .rstrip(".!?")
            )

            save_memory(
                key,
                value
            )


# =========================================================
# RESPONSE CLEANUP
# =========================================================

def clean_jarvis_reply(text):
    if not text:
        return ""

    text = re.sub(
        r"【[^】]+】",
        "",
        text
    )

    text = re.sub(
        r"\[\d+\]",
        "",
        text
    )

    text = re.sub(
        r"\[([^\]]+)\]\([^)]+\)",
        r"\1",
        text
    )

    text = re.sub(
        r"https?://\S+",
        "",
        text
    )

    text = re.sub(
        r"\n+(Sources?|References?):.*$",
        "",
        text,
        flags=re.IGNORECASE | re.DOTALL
    )

    text = text.replace("**", "")
    text = text.replace("__", "")
    text = text.replace("`", "")

    text = re.sub(
        r"[ \t]+",
        " ",
        text
    )

    text = re.sub(
        r"\n{3,}",
        "\n\n",
        text
    )

    return text.strip()


# =========================================================
# INITIALIZE MEMORY
# =========================================================

init_memory()


# =========================================================
# STATIC FILE ROUTES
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
# CHAT ROUTE
# =========================================================

@app.route("/api/chat", methods=["POST"])
def chat():

    try:
        data = request.get_json(
            silent=True
        ) or {}

        user_message = (
            data.get(
                "message",
                ""
            )
            .strip()
        )

        if not user_message:
            return jsonify({
                "error": "Empty message"
            }), 400

        message_lower = (
            user_message
            .lower()
            .strip()
        )

        message_key = re.sub(
            r"[^\w\s']",
            "",
            message_lower
        ).strip()


        # =================================================
        # REMEMBER THAT...
        # =================================================

        if message_lower.startswith(
            "remember that "
        ):
            fact = user_message[
                len("remember that "):
            ].strip()

            parts = re.split(
                r"\s+is\s+",
                fact,
                maxsplit=1,
                flags=re.IGNORECASE
            )

            if len(parts) != 2:
                return jsonify({
                    "reply":
                    "Please phrase it like: "
                    "Remember that my name is Yousuf."
                })

            key = normalize_memory_key(
                parts[0]
            )

            value = (
                parts[1]
                .strip()
                .rstrip(".!?")
            )

            if not key or not value:
                return jsonify({
                    "reply":
                    "Please give me both "
                    "a memory name and value."
                })

            save_memory(
                key,
                value
            )

            return jsonify({
                "reply":
                f"I'll remember that your "
                f"{key} is {value}."
            })


        # =================================================
        # FORGET THAT...
        # =================================================

        if message_lower.startswith(
            "forget that "
        ):
            key = user_message[
                len("forget that "):
            ].strip()

            key = normalize_memory_key(
                key
            )

            delete_memory(
                key
            )

            return jsonify({
                "reply":
                f"I've forgotten {key}."
            })


        # =================================================
        # AUTOMATIC MEMORY
        # =================================================

        auto_save_personal_memory(
            user_message
        )


        # =================================================
        # DATE / TIME
        # =================================================

        today = datetime.now().strftime(
            "%B %d, %Y"
        )

        current_time = (
            datetime.now()
            .strftime("%I:%M %p")
            .lstrip("0")
        )


        # =================================================
        # NAME RECALL
        # =================================================

        name_questions = {
            "what is my name",
            "what's my name",
            "whats my name",
            "do you know my name",
            "tell me my name"
        }

        if message_key in name_questions:
            name = get_memory(
                "name"
            )

            if name:
                return jsonify({
                    "reply":
                    f"Your name is {name}."
                })

            return jsonify({
                "reply":
                "I don't know your name yet."
            })


        # =================================================
        # BIRTHDAY RECALL
        # =================================================

        birthday_questions = {
            "what is my birthday",
            "what's my birthday",
            "whats my birthday",
            "when is my birthday",
            "what is my date of birth",
            "what's my date of birth",
            "whats my date of birth",
            "what is my dob",
            "what's my dob",
            "whats my dob"
        }

        if message_key in birthday_questions:
            birthday = get_memory(
                "birthday"
            )

            if birthday:
                return jsonify({
                    "reply":
                    f"Your birthday is "
                    f"{birthday}."
                })

            return jsonify({
                "reply":
                "I don't know your birthday yet."
            })


        # =================================================
        # AGE RECALL
        # =================================================

        age_questions = {
            "how old am i",
            "what is my age",
            "what's my age",
            "whats my age"
        }

        if message_key in age_questions:
            birthday = get_memory(
                "birthday"
            )

            if birthday:
                age = calculate_age_from_birthday(
                    birthday
                )

                if age is not None:
                    return jsonify({
                        "reply":
                        f"You are {age} years old."
                    })

            saved_age = get_memory(
                "age"
            )

            if saved_age:
                return jsonify({
                    "reply":
                    f"You are {saved_age} years old."
                })

            return jsonify({
                "reply":
                "I don't know your age yet."
            })


        # =================================================
        # FAVORITE GAME RECALL
        # =================================================

        favorite_game_questions = {
            "what is my favorite game",
            "what's my favorite game",
            "whats my favorite game",
            "what is my favourite game",
            "what's my favourite game",
            "whats my favourite game",
            "tell me my favorite game",
            "do you know my favorite game"
        }

        if message_key in favorite_game_questions:
            game = get_memory(
                "favorite game"
            )

            if game:
                return jsonify({
                    "reply":
                    f"Your favorite game is "
                    f"{game}."
                })

            return jsonify({
                "reply":
                "I don't know your "
                "favorite game yet."
            })


        # =================================================
        # DATE QUESTIONS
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
            "what day is today"
        }

        if message_key in date_questions:
            return jsonify({
                "reply":
                f"Today is {today}."
            })


        # =================================================
        # TIME QUESTIONS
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
                "reply":
                f"It's {current_time}."
            })


        # =================================================
        # BUILD MEMORY FOR AI
        # =================================================

        memories = get_all_memories()

        birthday = memories.get(
            "birthday"
        )

        if birthday:
            calculated_age = (
                calculate_age_from_birthday(
                    birthday
                )
            )

            if calculated_age is not None:
                memories[
                    "age"
                ] = str(
                    calculated_age
                )

        if memories:
            memory_text = "\n".join(
                f"- {key}: {value}"
                for key, value
                in memories.items()
            )

        else:
            memory_text = (
                "No permanent memories "
                "have been stored."
            )


        # =================================================
        # CURRENT / WEB DETECTION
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
            "news",
            "weather",
            "yesterday",
            "tomorrow",
            "release date",
            "released",
            "search the web",
            "search online",
            "look up",
            "breaking news"
        ]

        needs_web = any(
            keyword in message_lower
            for keyword
            in current_keywords
        )


        # =================================================
        # SYSTEM PROMPT
        # =================================================

        system_prompt = f"""
You are JARVIS, a personal AI assistant.

Today's date is {today}.
The current local time is {current_time}.

Permanent memory about the user:

{memory_text}

RULES:

- Answer the user's question immediately.
- Be concise by default.
- For multiple-choice questions, clearly give the correct answer.
- Give a short explanation when useful.
- Do not repeat the question.
- Do not mention internal tools or model names.
- Do not mention searching unless asked.
- Do not include unnecessary sources or URLs.
- Write naturally for text-to-speech.
- Use permanent memory when relevant.
- Do not mention unrelated memories.
- If newer information conflicts with memory, trust newer information.
"""


        # =================================================
        # MODEL CALL HELPER
        # =================================================

        def call_model(model_name):
            return (
                client
                .chat
                .completions
                .create(
                    model=model_name,
                    messages=[
                        {
                            "role":
                            "system",
                            "content":
                            system_prompt
                        },
                        {
                            "role":
                            "user",
                            "content":
                            user_message
                        }
                    ],
                    max_completion_tokens=500
                )
            )


        # =================================================
        # MODEL SELECTION
        # =================================================

        response = None
        errors = []

        if needs_web:
            model_list = [
                "groq/compound-mini",
                "openai/gpt-oss-20b",
                "llama-3.1-8b-instant"
            ]

        else:
            model_list = [
                "openai/gpt-oss-20b",
                "llama-3.1-8b-instant"
            ]

        for model_name in model_list:
            try:
                response = call_model(
                    model_name
                )

                break

            except Exception as e:
                errors.append(
                    f"{model_name}: {e}"
                )


        if response is None:
            raise RuntimeError(
                "All models failed: "
                + " | ".join(errors)
            )


        # =================================================
        # RESPONSE
        # =================================================

        raw_reply = (
            response
            .choices[0]
            .message
            .content
        )

        reply = clean_jarvis_reply(
            raw_reply
        )

        if not reply:
            raise RuntimeError(
                "The model returned "
                "an empty response."
            )

        return jsonify({
            "reply": reply
        })


    except Exception as e:

        print(
            "JARVIS CHAT ERROR:",
            str(e)
        )

        return jsonify({
            "error": str(e)
        }), 500


# =========================================================
# SPEECH TO TEXT
# =========================================================

@app.route(
    "/api/transcribe",
    methods=["POST"]
)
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
                    model=
                    "whisper-large-v3-turbo"
                )
            )

        return jsonify({
            "transcript":
            transcription.text
        })


    except Exception as e:

        print(
            "TRANSCRIPTION ERROR:",
            str(e)
        )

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
    communicate = (
        edge_tts.Communicate(
            text,
            "en-GB-RyanNeural",
            volume="+100%"
        )
    )

    await communicate.save(
        output_path
    )


@app.route(
    "/api/tts",
    methods=["POST"]
)
def tts():

    original_path = None
    boosted_path = None

    try:
        data = (
            request.get_json(
                silent=True
            )
            or {}
        )

        text = (
            data.get(
                "text",
                ""
            )
            .strip()
        )

        if not text:
            return jsonify({
                "error":
                "Empty text"
            }), 400

        temp = (
            tempfile
            .NamedTemporaryFile(
                delete=False,
                suffix=".mp3"
            )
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
            original_path.replace(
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
                "loudnorm=I=-10:TP=-0.3:LRA=7,volume=2.0",
                boosted_path
            ],
            check=True,
            stdout=
            subprocess.DEVNULL,
            stderr=
            subprocess.DEVNULL
        )

        return send_file(
            boosted_path,
            mimetype="audio/mpeg"
        )


    except Exception as e:

        print(
            "TTS ERROR:",
            str(e)
        )

        return jsonify({
            "error": str(e)
        }), 500


    finally:

        for path in [
            original_path,
            boosted_path
        ]:

            if (
                path
                and os.path.exists(path)
            ):
                try:
                    os.remove(path)

                except Exception:
                    pass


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

    print(
        "JARVIS: Systems online."
    )

    app.run(
        host="0.0.0.0",
        port=port,
        debug=False
    )