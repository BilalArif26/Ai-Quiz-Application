import json
import os
from pathlib import Path
import streamlit as st
from openai import OpenAI


def get_api_key(key_name: str) -> str:
    """Safely fetches API keys from Streamlit Cloud Secrets first, then local .env."""
    # 1. Check Streamlit Cloud Secrets (for deployed app)
    try:
        if key_name in st.secrets:
            return str(st.secrets[key_name]).strip()
    except Exception:
        pass

    # 2. Check OS environment variables
    if os.getenv(key_name):
        return os.getenv(key_name, "").strip()

    # 3. Fallback: Read local .env file directly (for local development)
    base_dir = Path(__file__).resolve().parent
    for filename in [".env", ".env.txt"]:
        env_file = base_dir / filename
        if env_file.exists():
            for line in env_file.read_text(encoding="utf-8-sig").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == key_name:
                    return v.strip().strip('"').strip("'")
    return ""


PROVIDERS = {
    "Groq (Free Tier - OpenAI GPT-OSS & Llama)": {
        "base_url": "https://api.groq.com/openai/v1",
        "key_name": "GROQ_API_KEY",
        "models": [
            "openai/gpt-oss-20b",
            "openai/gpt-oss-120b",
            "llama-3.1-8b-instant",
            "llama-3.3-70b-versatile",
        ],
    },
    "Google Gemini (Free Tier)": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "key_name": "GEMINI_API_KEY",
        "models": [
            "gemini-3.8-flash",
            "gemini-4-hydrogen",
            "gemini-3.5-flash-lite",
        ],
    },
}

st.set_page_config(page_title="AI Quiz Generator", page_icon="🧠", layout="centered")
st.title("🧠 AI Quiz Generator")
st.caption("Powered by Free Groq (GPT-OSS / Llama) & Free Google Gemini")

# Sidebar controls
with st.sidebar:
    st.header("AI Model")
    provider_name = st.selectbox("Select Provider", list(PROVIDERS.keys()))
    provider_cfg = PROVIDERS[provider_name]
    selected_model = st.selectbox("Select Free Model", provider_cfg["models"])

    st.divider()
    st.header("Quiz Settings")
    topic_input = st.text_input("Topic", placeholder="e.g., Operating Systems, Python, Cloud Computing")
    difficulty = st.selectbox("Difficulty", ["Easy", "Medium", "Hard"], index=1)
    num_questions = st.slider("Questions", min_value=3, max_value=10, value=5)
    generate_btn = st.button("Generate Quiz", type="primary", use_container_width=True)

    # Key status indicator
    st.divider()
    groq_ok = bool(get_api_key("GROQ_API_KEY"))
    gemini_ok = bool(get_api_key("GEMINI_API_KEY"))
    st.caption(f"Groq Key: {'✅ Loaded' if groq_ok else '❌ Missing'}")
    st.caption(f"Gemini Key: {'✅ Loaded' if gemini_ok else '❌ Missing'}")


def fetch_quiz(
    api_key: str,
    base_url: str,
    model: str,
    topic: str,
    difficulty: str,
    num_questions: int,
) -> list[dict]:
    client = OpenAI(api_key=api_key, base_url=base_url)

    system_prompt = (
        "You are an expert quiz generator. Return ONLY valid JSON with a single top-level key 'questions'. "
        "Each item in 'questions' must contain: "
        "'question' (string), 'options' (array of 4 distinct strings), "
        "'answer' (string matching one of the options exactly), and "
        "'explanation' (1-sentence explanation of why the answer is correct)."
    )

    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": f"Generate {num_questions} {difficulty.lower()} multiple-choice questions on: {topic}.",
            },
        ],
        temperature=0.5,
        response_format={"type": "json_object"},
    )

    parsed = json.loads(response.choices[0].message.content)
    return parsed.get("questions", [])


# Session state initialization
if "quiz" not in st.session_state:
    st.session_state.quiz = None
if "active_meta" not in st.session_state:
    st.session_state.active_meta = {}
if "submitted" not in st.session_state:
    st.session_state.submitted = False

# Generate new quiz
if generate_btn:
    key_name = provider_cfg["key_name"]
    active_key = get_api_key(key_name)

    if not active_key:
        st.error(
            f"`{key_name}` is missing.\n\n"
            f"• **If deployed on Streamlit Cloud:** Add `{key_name} = \"your_key\"` in **Manage app → Settings → Secrets**.\n"
            f"• **If running locally:** Add `{key_name}=your_key` inside your `.env` file."
        )
    elif not topic_input.strip():
        st.warning("Please enter a topic first.")
    else:
        with st.spinner(f"Generating quiz using `{selected_model}`..."):
            try:
                st.session_state.quiz = fetch_quiz(
                    api_key=active_key,
                    base_url=provider_cfg["base_url"],
                    model=selected_model,
                    topic=topic_input.strip(),
                    difficulty=difficulty,
                    num_questions=num_questions,
                )
                st.session_state.active_meta = {
                    "topic": topic_input.strip(),
                    "difficulty": difficulty,
                    "model": selected_model,
                }
                st.session_state.submitted = False
            except Exception as err:
                st.error(f"Failed to generate quiz: {err}")

# Display interactive quiz form
if st.session_state.quiz:
    meta = st.session_state.active_meta
    st.subheader(f"{meta.get('topic')} — {meta.get('difficulty')}")
    st.caption(f"Model used: `{meta.get('model')}`")

    with st.form("streamlit_quiz_form"):
        selections = {}
        for i, q in enumerate(st.session_state.quiz):
            st.markdown(f"**{i + 1}. {q['question']}**")
            selections[i] = st.radio(
                label=f"Question {i + 1}",
                options=q["options"],
                index=None,
                key=f"radio_{i}",
                label_visibility="collapsed",
            )
            st.divider()

        if st.form_submit_button("Check Answers", type="primary"):
            st.session_state.submitted = True

    if st.session_state.submitted:
        score = 0
        total = len(st.session_state.quiz)

        for i, q in enumerate(st.session_state.quiz):
            picked = selections.get(i)
            correct = q["answer"]

            if picked == correct:
                score += 1
                st.success(f"**Q{i + 1}: Correct** — {q['explanation']}")
            else:
                st.error(
                    f"**Q{i + 1}: Wrong** (Your answer: `{picked or 'None'}` | "
                    f"Correct: **{correct}**) — {q['explanation']}"
                )

        st.metric("Score", f"{score} / {total}", f"{round((score / total) * 100)}%")
else:
    st.info("Enter a topic in the sidebar and click **Generate Quiz**.")
