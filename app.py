import io
import json
import os
import random
import re
import sqlite3
import string
import tempfile
import textwrap
import time
from datetime import datetime
from pathlib import Path

import requests
import streamlit as st
from bs4 import BeautifulSoup
from docx import Document
from fpdf import FPDF
from openai import OpenAI
from pptx import Presentation
from pypdf import PdfReader

# ==========================================
# PAGE CONFIG & WRITABLE DB PATH
# ==========================================
st.set_page_config(
    page_title="Quizty Pro",
    layout="wide",
    initial_sidebar_state="collapsed",
)

BASE_DIR = Path(__file__).resolve().parent


def resolve_db_path() -> Path:
    local_db = BASE_DIR / "quizty_studio.db"
    try:
        conn = sqlite3.connect(local_db)
        conn.execute("CREATE TABLE IF NOT EXISTS _health (id INTEGER)")
        conn.commit()
        conn.close()
        return local_db
    except Exception:
        return Path(tempfile.gettempdir()) / "quizty_studio.db"


DB_PATH = resolve_db_path()


# ==========================================
# CREDENTIAL RESOLVER & AUTO-SANITIZER
# ==========================================
def sanitize_key(raw: str, key_name: str) -> str:
    if not raw:
        return ""
    val = str(raw).strip().strip('"').strip("'").strip()
    if val.startswith(f"{key_name}="):
        val = val.split("=", 1)[1].strip().strip('"').strip("'")
    if val.lower().startswith("bearer "):
        val = val[7:].strip()
    return val


def get_api_key(key_name: str) -> str:
    override = st.session_state.get(f"override_{key_name}", "")
    if override.strip():
        return sanitize_key(override, key_name)

    try:
        if key_name in st.secrets:
            return sanitize_key(st.secrets[key_name], key_name)
    except Exception:
        pass

    if os.getenv(key_name):
        return sanitize_key(os.getenv(key_name, ""), key_name)

    for filename in [".env", ".env.txt"]:
        env_file = BASE_DIR / filename
        if env_file.exists():
            try:
                for line in env_file.read_text(encoding="utf-8-sig").splitlines():
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    if k.strip() == key_name:
                        return sanitize_key(v, key_name)
            except Exception:
                pass
    return ""


def mask_key(key: str) -> str:
    if not key:
        return "Not Loaded"
    if len(key) <= 10:
        return "Loaded"
    return f"{key[:6]}...{key[-4:]}"


# ==========================================
# INLINE BOTTOM ALERT SYSTEM
# ==========================================
def push_alert(message: str, level: str = "info", title: str | None = None):
    default_titles = {
        "success": "Success",
        "warning": "Warning",
        "error": "Error",
        "info": "Notice",
    }
    st.session_state.inline_alerts.append(
        {
            "level": level if level in default_titles else "info",
            "title": title or default_titles.get(level, "Notice"),
            "message": str(message),
        }
    )


def render_bottom_alerts():
    alerts = st.session_state.get("inline_alerts", [])
    if not alerts:
        return

    st.markdown("---")
    for item in alerts[-4:]:
        lvl = item["level"]
        text = f"**{item['title']}:** {item['message']}"
        if lvl == "error":
            st.error(text)
        elif lvl == "warning":
            st.warning(text)
        elif lvl == "success":
            st.success(text)
        else:
            st.info(text)
    st.session_state.inline_alerts = []


# ==========================================
# CUSTOM EXCEPTIONS FOR CLEAR ALERTS
# ==========================================
class DailyLimitReachedError(Exception):
    def __init__(self, model_name: str, provider: str, details: str = ""):
        self.model_name = model_name
        self.provider = provider
        self.details = details
        super().__init__(
            f"Daily Limit Reached: Free daily quota exceeded for {model_name} ({provider}). "
            f"Switch to another model or wait for daily reset."
        )


def is_quota_limit_error(status_code: int | None, error_text: str) -> bool:
    txt = error_text.lower()
    if status_code == 429:
        return True
    quota_markers = [
        "rate_limit_exceeded",
        "rate limit",
        "quota",
        "resource_exhausted",
        "tokens per day",
        "requests per day",
        "tpd",
        "rpd",
        "limit reached",
        "exceeded your current quota",
    ]
    return any(m in txt for m in quota_markers)


# ==========================================
# DYNAMIC & DEFAULT FREE MODEL CATALOG
# ==========================================
DEFAULT_MODELS = [
    {
        "id": "groq::llama-3.3-70b-versatile",
        "label": "Llama 3.3 70B  —  Groq (Versatile)",
        "short_name": "Llama 3.3 70B",
        "provider": "Groq",
        "model_id": "llama-3.3-70b-versatile",
        "key_name": "GROQ_API_KEY",
        "desc": "High-accuracy academic reasoning on Groq free tier.",
    },
    {
        "id": "groq::llama-3.1-8b-instant",
        "label": "Llama 3.1 8B  —  Groq (Instant)",
        "short_name": "Llama 3.1 8B",
        "provider": "Groq",
        "model_id": "llama-3.1-8b-instant",
        "key_name": "GROQ_API_KEY",
        "desc": "Ultra-fast speed and high daily free quota on Groq.",
    },
    {
        "id": "gemini::gemini-2.5-flash",
        "label": "Gemini 2.5 Flash  —  Google (Standard)",
        "short_name": "Gemini 2.5 Flash",
        "provider": "Google Gemini",
        "model_id": "gemini-2.5-flash",
        "key_name": "GEMINI_API_KEY",
        "desc": "Google Gemini free-tier model with strong structured JSON output.",
    },
    {
        "id": "gemini::gemini-2.5-flash-lite",
        "label": "Gemini 2.5 Flash-Lite  —  Google (Fast)",
        "short_name": "Gemini 2.5 Flash-Lite",
        "provider": "Google Gemini",
        "model_id": "gemini-2.5-flash-lite",
        "key_name": "GEMINI_API_KEY",
        "desc": "Lightweight Google Gemini free-tier model for fast generation.",
    },
]


def fetch_live_available_models() -> list[dict]:
    discovered = []

    groq_key = get_api_key("GROQ_API_KEY")
    if groq_key:
        try:
            r = requests.get(
                "https://api.groq.com/openai/v1/models",
                headers={"Authorization": f"Bearer {groq_key}"},
                timeout=8,
            )
            if r.status_code == 200:
                skip_words = ("whisper", "guard", "tts", "playai", "embed", "orpheus")
                for m in r.json().get("data", []):
                    mid = m.get("id", "")
                    if not mid or any(w in mid.lower() for w in skip_words):
                        continue
                    discovered.append(
                        {
                            "id": f"groq::{mid}",
                            "label": f"{mid}  —  Groq (Active)",
                            "short_name": mid,
                            "provider": "Groq",
                            "model_id": mid,
                            "key_name": "GROQ_API_KEY",
                            "desc": f"Verified active model on your Groq account ({mid}).",
                        }
                    )
        except Exception:
            pass

    gemini_key = get_api_key("GEMINI_API_KEY")
    if gemini_key:
        try:
            r = requests.get(
                f"https://generativelanguage.googleapis.com/v1beta/models?key={gemini_key}",
                timeout=8,
            )
            if r.status_code == 200:
                for m in r.json().get("models", []):
                    methods = m.get("supportedGenerationMethods", [])
                    full_name = m.get("name", "")
                    mid = full_name.replace("models/", "")
                    disp = m.get("displayName", mid)
                    if "generateContent" not in methods:
                        continue
                    if "gemini" not in mid.lower() or "embedding" in mid.lower() or "imagen" in mid.lower():
                        continue
                    discovered.append(
                        {
                            "id": f"gemini::{mid}",
                            "label": f"{disp} ({mid})  —  Google Gemini",
                            "short_name": disp,
                            "provider": "Google Gemini",
                            "model_id": mid,
                            "key_name": "GEMINI_API_KEY",
                            "desc": f"Verified active Google Gemini model ({mid}).",
                        }
                    )
        except Exception:
            pass

    return discovered


# ==========================================
# UNIFIED PROVIDER CALLER (NATIVE GEMINI + GROQ)
# ==========================================
def extract_clean_json(raw_text: str) -> dict:
    txt = (raw_text or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt, flags=re.IGNORECASE)
        txt = re.sub(r"\s*```$", "", txt)
    try:
        return json.loads(txt)
    except Exception:
        start = txt.find("{")
        end = txt.rfind("}")
        if start != -1 and end != -1 and end > start:
            return json.loads(txt[start : end + 1])
        raise


def invoke_single_model(
    cfg: dict,
    messages: list[dict],
    temperature: float = 0.72,
    json_mode: bool = True,
    max_tokens: int | None = None,
) -> str:
    api_key = get_api_key(cfg["key_name"])
    if not api_key:
        raise RuntimeError(f"{cfg['key_name']} is missing. Add your API key in Settings or Streamlit Secrets.")

    if cfg["provider"] == "Groq":
        client = OpenAI(api_key=api_key, base_url="[https://api.groq.com/openai/v1](https://api.groq.com/openai/v1)")
        try:
            kwargs = {
                "model": cfg["model_id"],
                "messages": messages,
                "temperature": temperature,
            }
            if json_mode:
                kwargs["response_format"] = {"type": "json_object"}
            if max_tokens:
                kwargs["max_tokens"] = max_tokens
            resp = client.chat.completions.create(**kwargs)
            return resp.choices[0].message.content
        except Exception as err:
            err_str = str(err)
            status = getattr(err, "status_code", None)
            if is_quota_limit_error(status, err_str):
                raise DailyLimitReachedError(cfg["short_name"], "Groq", err_str)
            if json_mode and ("json" in err_str.lower() or status == 400):
                kwargs.pop("response_format", None)
                resp = client.chat.completions.create(**kwargs)
                return resp.choices[0].message.content
            if status == 404 or "404" in err_str:
                raise RuntimeError(
                    f"Model '{cfg['model_id']}' is not enabled on your Groq account. "
                    f"Click 'Refresh Available Models' in Settings."
                )
            raise RuntimeError(err_str)

    url = f"[https://generativelanguage.googleapis.com/v1beta/models/](https://generativelanguage.googleapis.com/v1beta/models/){cfg['model_id']}:generateContent?key={api_key}"
    system_parts = []
    contents = []
    for msg in messages:
        role = msg.get("role", "user")
        text = msg.get("content", "")
        if role == "system":
            system_parts.append({"text": text})
        else:
            gemini_role = "model" if role == "assistant" else "user"
            contents.append({"role": gemini_role, "parts": [{"text": text}]})

    gen_config: dict = {"temperature": temperature}
    if json_mode:
        gen_config["responseMimeType"] = "application/json"
    if max_tokens:
        gen_config["maxOutputTokens"] = max_tokens

    payload: dict = {"contents": contents, "generationConfig": gen_config}
    if system_parts:
        payload["systemInstruction"] = {"parts": system_parts}

    resp = requests.post(url, json=payload, timeout=45)
    if resp.status_code == 200:
        data = resp.json()
        candidates = data.get("candidates", [])
        if not candidates:
            raise RuntimeError("Gemini returned an empty response.")
        parts = candidates[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts)

    err_body = resp.text
    if is_quota_limit_error(resp.status_code, err_body):
        raise DailyLimitReachedError(cfg["short_name"], "Google Gemini", err_body)
    if resp.status_code == 404:
        raise RuntimeError(
            f"Model '{cfg['model_id']}' is not available for your Gemini API key. "
            f"Click 'Refresh Available Models' in Settings."
        )
    if resp.status_code in (401, 403):
        raise RuntimeError(f"Invalid API key or permission denied ({resp.status_code}).")
    raise RuntimeError(f"HTTP {resp.status_code}: {err_body[:200]}")


def call_llm_with_limit_guard(
    primary_cfg: dict,
    catalog: list[dict],
    messages: list[dict],
    temperature: float = 0.72,
    json_mode: bool = True,
) -> tuple[str, str]:
    order = [primary_cfg] + [m for m in catalog if m["id"] != primary_cfg["id"]]
    limit_hit_models = []
    last_err = None

    for cfg in order:
        if not get_api_key(cfg["key_name"]):
            continue
        for attempt in range(2):
            try:
                out = invoke_single_model(cfg, messages, temperature=temperature, json_mode=json_mode)
                if limit_hit_models:
                    push_alert(
                        f"Daily limit reached for {', '.join(limit_hit_models)}. Switched to {cfg['short_name']}.",
                        level="warning",
                        title="Model Failover",
                    )
                return out, cfg["short_name"]
            except DailyLimitReachedError as lim_err:
                limit_hit_models.append(lim_err.model_name)
                last_err = lim_err
                break
            except Exception as err:
                last_err = err
                if "503" in str(err) or "overloaded" in str(err).lower():
                    time.sleep(1.2)
                    continue
                break

    if limit_hit_models and isinstance(last_err, DailyLimitReachedError):
        raise DailyLimitReachedError(
            ", ".join(limit_hit_models),
            "Configured Providers",
        )
    raise RuntimeError(str(last_err) if last_err else "No active model is currently responding.")


# ==========================================
# DATABASE (SQLITE) — QUESTION BANKS & ATTEMPTS
# ==========================================
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS question_banks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            join_code TEXT UNIQUE,
            title TEXT,
            topic TEXT,
            difficulty TEXT,
            format_type TEXT,
            questions_json TEXT,
            created_at TEXT
        )
        """
    )
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bank_id INTEGER,
            join_code TEXT,
            learner_name TEXT,
            quiz_title TEXT,
            score REAL,
            total INTEGER,
            percentage REAL,
            completed_at TEXT
        )
        """
    )
    conn.commit()
    conn.close()


init_db()


def generate_join_code(length: int = 6) -> str:
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=length))


def save_bank_to_db(title: str, topic: str, difficulty: str, format_type: str, questions: list[dict]) -> tuple[int, str]:
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    code = generate_join_code()
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    c.execute(
        """
        INSERT INTO question_banks (join_code, title, topic, difficulty, format_type, questions_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (code, title, topic, difficulty, format_type, json.dumps(questions), now),
    )
    bank_id = c.lastrowid
    conn.commit()
    conn.close()
    return bank_id, code


def update_bank_questions(bank_id: int, questions: list[dict]):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("UPDATE question_banks SET questions_json = ? WHERE id = ?", (json.dumps(questions), bank_id))
    conn.commit()
    conn.close()


def get_all_banks() -> list[dict]:
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT id, join_code, title, topic, difficulty, format_type, questions_json, created_at FROM question_banks ORDER BY id DESC")
    rows = c.fetchall()
    conn.close()
    return [
        {
            "id": r[0],
            "join_code": r[1],
            "title": r[2],
            "topic": r[3],
            "difficulty": r[4],
            "format_type": r[5],
            "questions": json.loads(r[6]),
            "created_at": r[7],
        }
        for r in rows
    ]


def delete_bank(bank_id: int):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("DELETE FROM question_banks WHERE id = ?", (bank_id,))
    conn.commit()
    conn.close()


def save_attempt(bank_id: int | None, join_code: str, learner_name: str, quiz_title: str, score: float, total: int):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    pct = round((score / total) * 100, 1) if total > 0 else 0.0
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    c.execute(
        """
        INSERT INTO attempts (bank_id, join_code, learner_name, quiz_title, score, total, percentage, completed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (bank_id, join_code, learner_name or "Learner", quiz_title, score, total, pct, now),
    )
    conn.commit()
    conn.close()


def get_attempts(join_code: str | None = None) -> list[dict]:
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    if join_code:
        c.execute(
            "SELECT learner_name, quiz_title, score, total, percentage, completed_at, join_code FROM attempts WHERE UPPER(join_code) = ? ORDER BY percentage DESC, id DESC",
            (join_code.strip().upper(),),
        )
    else:
        c.execute(
            "SELECT learner_name, quiz_title, score, total, percentage, completed_at, join_code FROM attempts ORDER BY id DESC"
        )
    rows = c.fetchall()
    conn.close()
    return [
        {
            "Learner": r[0],
            "Assessment": r[1],
            "Score": f"{int(r[2])}/{r[3]}",
            "Accuracy (%)": r[4],
            "Completed": r[5],
            "Code": r[6],
        }
        for r in rows
    ]


# ==========================================
# SESSION STATE INITIALIZATION
# ==========================================
state_defaults = {
    "screen": "home",
    "inline_alerts": [],
    "model_catalog": DEFAULT_MODELS,
    "selected_model_uid": DEFAULT_MODELS[0]["id"],
    "default_q_count": 10,
    "default_timer": 0,
    "default_include_answers": False,
    "active_bank_id": None,
    "active_join_code": "",
    "quiz_title": "",
    "quiz_topic": "",
    "quiz_difficulty": "Intermediate",
    "quiz_format": "Multiple Choice (MCQ)",
    "questions": [],
    "play_index": 0,
    "play_answers": {},
    "play_start_time": None,
    "time_limit_minutes": 0,
    "learner_name": "",
    "grading_results": [],
    "last_score": 0.0,
}
for k, v in state_defaults.items():
    if k not in st.session_state:
        st.session_state[k] = v


# ==========================================
# DOCUMENT / URL EXTRACTION
# ==========================================
def extract_text_from_uploads(uploaded_files) -> str:
    chunks = []
    for file in uploaded_files:
        name = file.name.lower()
        try:
            if name.endswith(".pdf"):
                reader = PdfReader(file)
                text = "\n".join(page.extract_text() or "" for page in reader.pages)
                chunks.append(f"[Document: {file.name}]\n{text}")
            elif name.endswith(".docx"):
                doc = Document(file)
                text = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
                chunks.append(f"[Document: {file.name}]\n{text}")
            elif name.endswith(".pptx"):
                prs = Presentation(file)
                slides = []
                for idx, slide in enumerate(prs.slides, 1):
                    texts = [s.text for s in slide.shapes if hasattr(s, "text") and s.text.strip()]
                    if texts:
                        slides.append(f"Slide {idx}: " + " | ".join(texts))
                chunks.append(f"[Presentation: {file.name}]\n" + "\n".join(slides))
            elif name.endswith((".txt", ".md", ".csv")):
                text = file.read().decode("utf-8", errors="ignore")
                chunks.append(f"[Notes: {file.name}]\n{text}")
        except Exception as err:
            push_alert(f"Skipped {file.name}: {err}", level="warning", title="File Skipped")
    return "\n\n".join(chunks)


def extract_text_from_url(url: str) -> str:
    if not url.strip():
        return ""
    try:
        resp = requests.get(url.strip(), headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header"]):
            tag.decompose()
        lines = [line.strip() for line in soup.get_text(separator="\n").splitlines() if line.strip()]
        return "\n".join(lines)[:15000]
    except Exception as err:
        push_alert(f"Could not fetch URL content: {err}", level="warning", title="URL Fetch Warning")
        return ""


# ==========================================
# QUESTION GENERATION & GRADING (AUTHENTIC MCQ OPTIONS)
# ==========================================
def get_prior_questions_for_topic(topic: str) -> list[str]:
    prior = []
    norm = topic.strip().lower()
    for bank in get_all_banks():
        if bank["topic"].strip().lower() == norm or norm in bank["title"].lower():
            for q in bank["questions"]:
                prior.append(q.get("question", ""))
    return prior[-40:]


def resolve_format_rule(format_type: str) -> str:
    fmt = (format_type or "").strip()
    if "Short Answer" in fmt and "Mixed" not in fmt and "Full" not in fmt:
        return "Generate ONLY type 'short_answer' questions with an empty options array [] and a concise model answer."
    if "Mixed" in fmt:
        return "Generate an equal mix of 'mcq' (4 authentic options) and 'short_answer' (options: []) questions."
    if "Full" in fmt:
        return (
            "Generate a varied mix of types: 'mcq' (4 authentic options), 'true_false' (options: ['True', 'False']), "
            "'fill_blank' (question contains '______', options: []), 'short_answer' (options: []), "
            "and 'ordering' (options: 4 items in their exact correct order)."
        )
    return "Generate ONLY type 'mcq' questions with 4 distinct, realistic, domain-authentic options."


def generate_questions_batch(
    model_cfg: dict,
    catalog: list[dict],
    topic: str,
    source_context: str,
    difficulty: str,
    format_type: str,
    count: int,
    avoid_list: list[str],
) -> tuple[list[dict], str]:
    all_generated = []
    batch_size = 8
    used_model_name = model_cfg["short_name"]
    clean_topic = (topic or "General Knowledge").strip()
    clean_diff = (difficulty or "Intermediate").strip()
    rule_text = resolve_format_rule(format_type)
    safety_loops = 0

    while len(all_generated) < count and safety_loops < 25:
        safety_loops += 1
        needed = min(batch_size, count - len(all_generated))
        nonce = f"{int(time.time() * 1000)}-{random.randint(1000, 9999)}"
        current_avoid = (avoid_list or []) + [q["question"] for q in all_generated]

        avoid_block = ""
        if current_avoid:
            avoid_block = (
                "\nNON-REPETITION CONSTRAINT: Do NOT repeat or reword these existing questions:\n- "
                + "\n- ".join(current_avoid[-15:])
            )

        context_block = f"\nSOURCE CONTENT:\n{source_context[:14000]}\n" if source_context.strip() else ""

        system_prompt = (
            "You are a senior university professor and subject-matter examiner. Write rigorous, authentic examination questions.\n"
            "STRICT MCQ OPTION QUALITY STANDARDS:\n"
            "1. Every 'mcq' MUST have 4 plausible, domain-authentic choices grounded in real terminology, formulas, mechanisms, or common learner misconceptions.\n"
            "2. NEVER use 'All of the above', 'None of the above', 'Both A and B', jokey/obviously absurd options, or placeholder text.\n"
            "3. Keep all 4 options homogeneous in grammatical form, technical depth, and approximate length so the correct answer cannot be guessed by length or phrasing cues.\n"
            "4. Ensure ONLY ONE option is unambiguously factually correct, while the 3 distractors represent genuine near-miss concepts.\n"
            "5. Do NOT include letter prefixes like 'A)' or '1.' inside the option strings.\n\n"
            "Return ONLY valid JSON with a single top-level key 'questions'. "
            "Each object in 'questions' must include:\n"
            "- 'type': 'mcq' | 'true_false' | 'fill_blank' | 'short_answer' | 'ordering'\n"
            "- 'question': clear, self-contained question stem\n"
            "- 'options': 4 authentic strings for 'mcq', ['True', 'False'] for 'true_false', 4 correctly ordered items for 'ordering', or [] for 'short_answer'/'fill_blank'\n"
            "- 'answer': exact character-for-character matching string from 'options' for 'mcq'/'true_false', ordered sequence for 'ordering', or concise reference answer for 'short_answer'/'fill_blank'\n"
            "- 'hint': brief conceptual clue without revealing the answer\n"
            "- 'explanation': concise 1-2 sentence rationale explaining why the correct answer is right and why key distractors are wrong\n"
            "-
