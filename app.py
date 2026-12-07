import json
import os
import streamlit as st
from groq import Groq
from dotenv import load_dotenv

load_dotenv()

st.set_page_config(page_title="AI Quiz Generator", page_icon="🧠", layout="centered")
st.title("🧠 AI Quiz Generator")
st.caption("Built with Streamlit & Groq Free Tier (`llama-3.1-8b-instant`)")

# Sidebar controls
with st.sidebar:
    st.header("Quiz Settings")
    api_key = st.text_input(
        "Groq API Key",
        value=os.getenv("GROQ_API_KEY", ""),
        type="password",
        help="Get your free key at console.groq.com",
    )
    topic_input = st.text_input("Topic", placeholder="e.g., Data Structures, Python, Cloud Computing")
    difficulty = st.selectbox("Difficulty", ["Easy", "Medium", "Hard"], index=1)
    num_questions = st.slider("Questions", min_value=3, max_value=10, value=5)
    generate_btn = st.button("Generate Quiz", type="primary", use_container_width=True)


def fetch_quiz_from_groq(client: Groq, topic: str, difficulty: str, num_questions: int) -> list[dict]:
    system_prompt = (
        "You are an expert quiz generator. Return ONLY valid JSON with a single top-level key 'questions'. "
        "Each item in 'questions' must contain: "
        "'question' (string), 'options' (array of 4 distinct strings), "
        "'answer' (string matching one of the options exactly), and "
        "'explanation' (1-sentence explanation of why the answer is correct)."
    )

    response = client.chat.completions.create(
        model="llama-3.1-8b-instant",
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
        st.error("Enter your Groq API key in the sidebar first.")
    elif not topic_input.strip():
        st.warning("Enter a topic to generate questions.")
    else:
        with st.spinner("Generating quiz with Groq..."):
            try:
                client = Groq(api_key=api_key.strip())
                st.session_state.quiz = fetch_quiz_from_groq(
                    client, topic_input.strip(), difficulty, num_questions
                )
                st.session_state.active_meta = {
                    "topic": topic_input.strip(),
                    "difficulty": difficulty,
                }
                st.session_state.submitted = False
            except Exception as err:
                st.error(f"Failed to generate quiz: {err}")

# Display interactive Streamlit quiz form
if st.session_state.quiz:
    meta = st.session_state.active_meta
    st.subheader(f"{meta.get('topic')} — {meta.get('difficulty')}")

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
    st.info("Configure your API key and topic in the left sidebar, then click **Generate Quiz**.")
