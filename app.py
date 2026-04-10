import streamlit as st
import google.generativeai as genai
from pdf2image import convert_from_path
import json
import os
import io
import tempfile
import time
import re
from concurrent.futures import ThreadPoolExecutor

# ---------------- CONFIGURATION ----------------
POPPLER_PATH = r'C:\poppler\Library\bin'

st.set_page_config(
    page_title="Ultra-Fast Extraction: PDF to JSON",
    page_icon="⚡",
    layout="wide"
)

# ---------------- JSON CLEANER ----------------
def clean_json_response(text):
    if not text:
        return None

    try:
        # Remove markdown ```json ```
        text = re.sub(r'```(?:json)?', '', text).strip()

        # Extract only JSON array
        match = re.search(r'\[.*\]', text, re.DOTALL)
        if not match:
            return None

        text = match.group(0).strip()

        # Fix backslashes safely
        text = text.replace('\\', '\\\\')
        text = text.replace('\\\\\\\\', '\\\\')

        return json.loads(text)

    except Exception as e:
        print("Parsing error:", e)
        return None


# ---------------- FINAL CLEANUP (IMPORTANT FIX) ----------------
def final_cleanup(all_questions):
    seen_text = set()
    seen_number = set()
    cleaned = []

    for q in all_questions:

        question_text = q.get("question", "").strip()
        qid = str(q.get("questionid", "")).strip()

        # Skip garbage
        if len(question_text) < 20:
            continue

        # Remove duplicate by text
        if question_text in seen_text:
            continue

        # Remove duplicate by question number (if valid)
        if qid.isdigit():
            if int(qid) in seen_number:
                continue
            seen_number.add(int(qid))

        seen_text.add(question_text)
        cleaned.append(q)

    return cleaned


# ---------------- GEMINI PAGE PROCESS ----------------
def process_single_page(args):
    page_img, page_num, api_key, model_name = args

    try:
        genai.configure(api_key=api_key)
        model = genai.GenerativeModel(model_name)

        img_byte_arr = io.BytesIO()
        page_img.save(img_byte_arr, format='PNG')
        img_bytes = img_byte_arr.getvalue()

        # 🔴 PROMPT NOT CHANGED
        prompt = f"""
Task: Extract text from image to PURE JSON array with EXACT visual line breaks.

CRITICAL RULE:
1. Use <br> tag ONLY where the text actually breaks into a new line in the image.
2. Follow image layout exactly.
3. Extract text word-to-word. No extra explanation.
4. DO NOT hardcode "Physics" for every file.

Schema:
{{
 "questionid": "question number",
 "question": "",
 "option1": "",
 "option2": "",
 "option3": "",
 "option4": "",
 "Answer": "",
 "Explanation": "",
 "course": "Engineering",
 "subjectname": "Physics",
 "chapter": "As per image",
 "practice": "Units",
 "subtopic": null,
 "medium": "English",
 "difficulty": "Easy",
 "category": "7",
 "question_type": "MCQs",
 "EXAM": "As per image"
}}

RULES:
- JSON array [ ... ] only.
- Wrap ALL math in \\\\( ... \\\\).
- Use double backslashes for LaTeX.
"""

        for attempt in range(3):
            try:
                response = model.generate_content([
                    prompt,
                    {'mime_type': 'image/png', 'data': img_bytes}
                ])

                parsed = clean_json_response(response.text)

                if parsed:
                    return parsed

                time.sleep(1)

            except Exception as inner_e:
                if "429" in str(inner_e):
                    time.sleep(5)
                    continue
                return []

        return []

    except Exception as e:
        print(f"Critical error on Page {page_num}:", e)
        return []


# ---------------- UI ----------------
st.title("⚡ PDF to JSON")
st.markdown("---")

with st.sidebar:
    st.header("Settings")
    api_key = st.text_input("Gemini API Key:", type="password")
    num_threads = st.slider("Threads (Concurrency)", 1, 5, 2)
    model_choice = st.selectbox("Model", ["gemini-2.5-flash", "gemini-2.0-flash"])
    st.info("Threads 2-3 safe for free tier.")

uploaded_file = st.file_uploader("Upload Physics PDF", type=["pdf"])

if st.button("Start Bulk Extraction 🚀"):

    if not api_key or not uploaded_file:
        st.error("API Key aur PDF upload karna zaroori hai!")
        st.stop()

    try:
        # -------- PDF TO IMAGE --------
        with st.status("Phase 1: PDF to Image Conversion...") as status:

            with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp_file:
                tmp_file.write(uploaded_file.read())
                temp_pdf_path = tmp_file.name

            pages = convert_from_path(
                temp_pdf_path,
                dpi=200,
                poppler_path=POPPLER_PATH
            )

            status.update(
                label=f"Done! {len(pages)} Pages Loaded.",
                state="complete"
            )

        # -------- PROCESSING --------
        all_questions = []
        page_args = [(p, i+1, api_key, model_choice)
                     for i, p in enumerate(pages)]

        progress_bar = st.progress(0)
        status_text = st.empty()

        with ThreadPoolExecutor(max_workers=num_threads) as executor:

            results = executor.map(process_single_page, page_args)

            for i, result in enumerate(results):

                if result:
                    all_questions.extend(result)

                progress_bar.progress((i + 1) / len(pages))
                status_text.text(f"Processing Page {i+1}/{len(pages)}...")

        if os.path.exists(temp_pdf_path):
            os.remove(temp_pdf_path)

        # -------- FINAL CLEANING --------
        if all_questions:

            before_count = len(all_questions)

            all_questions = final_cleanup(all_questions)

            # Sort by original questionid if valid
            try:
                all_questions = sorted(
                    all_questions,
                    key=lambda x: int(x.get("questionid", 0))
                )
            except:
                pass

            # Reassign clean sequential IDs
            for idx, q in enumerate(all_questions):
                q["questionid"] = idx + 1

            after_count = len(all_questions)

            final_json = json.dumps(
                all_questions,
                indent=4,
                ensure_ascii=False
            )

            st.success(
                f"✅ Extraction Successful!\n"
                f"Raw Extracted: {before_count}\n"
                f"After Cleanup: {after_count}"
            )

            st.download_button(
                "📥 Download JSON Result",
                data=final_json,
                file_name="physics_questions.json",
                mime="application/json"
            )

            with st.expander("Preview (Top 5 Items)"):
                st.json(all_questions[:5])

        else:
            st.error("No questions found. API block ya model error ho sakta hai.")

    except Exception as global_error:
        st.error(f"Fatal Error: {str(global_error)}")
