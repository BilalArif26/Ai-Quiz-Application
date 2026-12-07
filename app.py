import json
import os
import streamlit as st
from openai import OpenAI
from dotenv import load_dotenv

load_dotenv()

PROVIDERS = {
    "Groq (Free Tier - OpenAI GPT-OSS & Llama)": {
        "base_url": "https://api.groq.com/openai/v1",
        "env_var": "GROQ_API_KEY",
        "help": "Free API key yahan se lein: console.groq.com (Credit card zaroori nahi)",
        "models": [
            "openai/gpt-oss-20b",       # OpenAI open-weight fast model (Free on Groq)
            "openai/gpt-oss-120b",      # OpenAI open-weight reasoning model (Free on Groq)
            "llama-3.1-8b-instant",     # Meta Llama fast model (Free on Groq)
            "llama-3.3-70b-versatile",  # Meta Llama 70B model (Free on Groq)
        ],
    },
    "Google Gemini (Free Tier)": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "env_var": "GEMINI_API_KEY",
        "help": "Free API key yahan se lein: aistudio.google.com (Credit card zaroori nahi)",
        "models": [
            "gemini-3.8-flash",         # Google Gemini fast & smart free model
            "gemini-4-hydrogen",        # Google Gemini 4 free tier model
            "gemini-3.5-flash-lite",    # Ultra-fast lightweight free model
        ],
    },
}

st.set_page_config(page_title="AI Quiz Generator", page_icon="🧠", layout="centered")
st.title("🧠 AI Quiz Generator")
st.caption("Supports Free ChatGPT (GPT-OSS via Groq) & Free Google Gemini Models")

# Sidebar controls
with st.sidebar:
    st.header("AI Provider & Model")
    provider_name = st.selectbox("Select Provider", list(PROVIDERS.keys()))
    provider_cfg = PROVIDERS[provider_name]

    api_key = st.text_input(
        f"{provider_cfg['env_var']}",
        value=os.getenv(provider_cfg["env_var"], ""),
        type="password",
        help=provider_cfg["help"],
    )
    selected_model = st.selectbox("Select Free Model", provider_cfg["models"])

    st.divider()
    st.header("Quiz Settings")
    topic_input = st.text_input("Topic", placeholder="e.g., Operating Systems, Python, Cloud Computing")
    difficulty = st.selectbox("Difficulty", ["Easy", "Medium", "Hard"], index=1)
    num_questions = st.slider("Questions", min_value=3, max_value=10, value=5)
    generate_btn = st.button("Generate Quiz", type="primary", use_container_width=True)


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
    if not api_key.strip():
        st.error(f"Sidebar mein apni `{provider_cfg['env_var']}` enter karein.")
    elif not topic_input.strip():
        st.warning("Quiz ke liye koi topic likhein.")
    else:
        with st.spinner(f"Generating quiz using `{selected_model}`..."):
            try:
                st.session_state.quiz = fetch_quiz(
                    api_key=api_key.strip(),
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

# Display interactive Streamlit quiz form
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
    st.info("Left sidebar se **Groq** ya **Google Gemini** select karein, free API key dalein, aur **Generate Quiz** par click karein.")
