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


app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=["200 per day", "50 per hour"]
)

client = Groq(
    api_key=os.environ.get("GROQ_API_KEY")
)


@app.route("/")
def home():
    return send_from_directory(".", "index.html")


@app.route("/manifest.webmanifest")
def manifest():
    return send_from_directory(".", "manifest.webmanifest")


@app.route("/service-worker.js")
def service_worker():
    return send_from_directory(".", "service-worker.js")


@app.route("/api/chat", methods=["POST"])
def chat():
    try:
        user_message = request.json.get("message", "").strip()

        if not user_message:
            return jsonify({
                "error": "Empty message"
            }), 400

        response = client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are JARVIS, a helpful personal AI assistant. "
                        "Respond clearly, conversationally, and concisely."
                    )
                },
                {
                    "role": "user",
                    "content": user_message
                }
            ]
        )

        reply = response.choices[0].message.content

        return jsonify({
            "reply": reply
        })

    except Exception as e:
        return jsonify({
            "error": str(e)
        }), 500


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


async def generate_tts(text, output_path):
    communicate = edge_tts.Communicate(
        text,
        "en-GB-RyanNeural",
volume="+100%"
    )

    await communicate.save(output_path)


@app.route("/api/tts", methods=["POST"])
def tts():
    output_path = None

    try:
        text = request.json.get("text", "").strip()

        if not text:
            return jsonify({
                "error": "Empty text"
            }), 400

        temp = tempfile.NamedTemporaryFile(
            delete=False,
            suffix=".mp3"
        )

        output_path = temp.name
        temp.close()

        asyncio.run(
            generate_tts(
                text,
                output_path
            )
        )

        boosted_path = output_path.replace(
            ".mp3",
            "_boosted.mp3"
        )

        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()

        subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-i", output_path,
                "-filter:a", "loudnorm=I=-10:TP=-0.3:LRA=7,volume=2.0",
                boosted_path
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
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


if __name__ == "__main__":
    port = int(
        os.environ.get("PORT", 5000)
    )

    app.run(
        host="0.0.0.0",
        port=port,
        debug=False
    )