"""Match scores: a quick 0-100 score for every job, and an AI grade for the best ones.

Quick score (no AI, no network): the job description (cached in data/jd/) against cv.md and the
profile. Skills both mention (40%), the title against your target roles (25%), the experience asked
against yours (25%) and the location (10%). Kept in data/scores.json and redone only for a job
whose description, or your CV / profile, changed.

AI grade: Claude (GRADE_MODEL, through the signed-in Claude Code CLI, see claude_bridge.py) reads the
description against cv.md and gives A-F, 0-100, a one-line summary and the gaps. Kept in
data/ai_grades.json. The dashboard grades a job when you open it, and once a day every ungraded job,
best-scored first (AI_GRADES_PER_DAY caps it; None = all), until Claude's usage limit stops it.
"""

import hashlib
import json
import re
import threading
import time
from datetime import date, datetime

from . import settings, store

SCORES = settings.DATA / "scores.json"
AI_GRADES = settings.DATA / "ai_grades.json"
AI_GRADES_PER_DAY = None  # no cap: every ungraded job
GRADE_MODEL = "claude-opus-5-5"
GRADE_WORKERS = 4  # grades at once (claude_bridge allows 6 calls at a time)
VERSION = 4  # bump when the scoring changes: every job is scored again

# name -> words or phrases, matched as whole words in the lower-cased CV and job description. Plain
# substring checks: regexes over 6,000 descriptions took over a minute.
SKILLS = {
    "Python": "python", "SQL": "sql", "C++": "c++", "Java": "java", "JavaScript": "javascript|node.js|nodejs",
    "TypeScript": "typescript", "Go": "golang", "Rust": "rust", "Scala": "scala",
    "PyTorch": "pytorch", "TensorFlow": "tensorflow", "Keras": "keras", "JAX": "jax",
    "scikit-learn": "scikit-learn|sklearn|scikit", "Pandas": "pandas", "NumPy": "numpy",
    "Machine learning": "machine learning|ml", "Deep learning": "deep learning|neural network|neural networks",
    "LLMs": "llm|llms|large language model|large language models|gpt|foundation model|foundation models",
    "Generative AI": "generative ai|genai|gen ai", "RAG": "rag|retrieval-augmented|retrieval augmented",
    "Fine-tuning": "fine-tuning|fine tuning|finetuning|fine-tune|fine tune|lora|qlora|peft|rlhf",
    "Prompt engineering": "prompt engineering|prompting|prompt design",
    "AI agents": "ai agent|ai agents|llm agents|autonomous agents|agentic|tool calling|function calling|multi-agent",
    "LangChain": "langchain", "LangGraph": "langgraph", "LlamaIndex": "llamaindex|llama index",
    "Hugging Face": "hugging face|huggingface", "Transformers": "transformer|transformers", "OpenAI API": "openai",
    "MCP": "mcp|model context protocol", "NLP": "nlp|natural language processing|natural language",
    "Computer vision": "computer vision|image recognition|image classification|object detection",
    "OpenCV": "opencv", "YOLO": "yolo|yolov8", "Speech": "speech|asr|wav2vec2|wav2vec|whisper",
    "Multimodal": "multimodal|multi-modal|vision-language|vision language|vlm|clip",
    "Vector databases": "vector database|vector databases|vector db|vector store|vector search|faiss|pinecone|weaviate|milvus|qdrant|chroma",
    "Search / ranking": "ranking|information retrieval|bm25|elasticsearch|solr|recommender system|recommendation system|search relevance",
    "Evaluation": "evals|eval|model evaluation|llm evaluation|mrr|f1|benchmarking",
    "MLOps": "mlops|model serving|model deployment|mlflow|kubeflow|wandb|weights & biases",
    "FastAPI": "fastapi", "Flask / Django": "flask|django", "REST APIs": "restful|rest api|rest apis",
    "Docker": "docker|containers|containerization", "Kubernetes": "kubernetes|k8s",
    "AWS": "aws|amazon web services|sagemaker", "GCP": "gcp|google cloud|vertex ai", "Azure": "azure",
    "Linux": "linux", "Git": "git|github", "CI/CD": "ci/cd|continuous integration",
    "Spark / big data": "spark|pyspark|hadoop|databricks|big data", "Airflow": "airflow",
    "Statistics": "statistics|statistical|a/b testing|a/b test|hypothesis testing|experiment design",
    "Data analysis": "data analysis|data analytics|analytics|tableau|power bi|looker",
    "Excel": "excel|spreadsheets", "React": "react|react.js", "System design": "system design|distributed systems|scalability",
    "Research / papers": "publications|published|research paper|research papers|phd|neurips|icml|cvpr",
    "Streamlit": "streamlit", "Figma": "figma",
}
_KEYS = {name: [f" {k} " for k in words.split("|")] for name, words in SKILLS.items()}
_CLEAN = re.compile(r"[^a-z0-9+#./&-]+")
_TITLE_WORDS = re.compile(r"\b(ai|a\.i\.|ml|machine learning|llm|genai|generative|nlp|applied|data scien\w*|"
                          r"research|computer vision|deep learning|mlops|prompt|agent\w*)\b", re.I)
_SENIOR = re.compile(r"\b(staff|principal|director|head of|vp|vice president|distinguished|chief)\b", re.I)
_SENIORISH = re.compile(r"\b(senior|sr\.?|lead|manager|architect)\b", re.I)
_INDIA = re.compile(r"\bindia\b|bengaluru|bangalore|hyderabad|pune|mumbai|gurgaon|gurugram|noida|delhi|chennai|"
                    r"kolkata|ahmedabad|jaipur|kochi|chandigarh", re.I)

_lock = threading.Lock()


def _skills_in(text: str) -> set[str]:
    # Lower-case, punctuation to spaces (keeping c++, ci/cd, node.js, fine-tuning), and a trailing "."
    # or "," off each word, so " python " matches "Python," and "Python." too.
    t = _CLEAN.sub(" ", (text or "").lower())
    t = " " + re.sub(r"[.,/-]+(?= |$)", "", t) + " "
    return {name for name, keys in _KEYS.items() if any(k in t for k in keys)}


def _me() -> dict:
    """What the scores compare against, with a fingerprint that changes when the CV or profile does."""
    cv = settings.CV.read_text(encoding="utf-8") if settings.CV.exists() else ""
    prof = store.read_yaml(settings.PROFILE) or {}
    cand = prof.get("candidate") or {}
    roles = [str(r).lower() for r in cand.get("target_roles") or []]
    try:
        exp = float(cand.get("experience_years") or 0)
    except (TypeError, ValueError):
        exp = 0.0
    fp = hashlib.sha1(f"{VERSION}|{cv}|{roles}|{exp}".encode()).hexdigest()[:12]
    return {"skills": _skills_in(cv), "roles": roles, "exp": exp, "fp": fp}


def quick_score(job: dict, jd_text: str, me: dict) -> dict:
    """{score 0-100, skills: shared skills, gaps: skills the job asks that the CV doesn't show}."""
    asked = _skills_in(jd_text)
    shared = asked & me["skills"]
    skills = len(shared) / max(6, len(asked)) if asked else 0.3

    title = (job.get("title") or "").lower()
    if any(r and r in title for r in me["roles"]):
        t = 1.0
    elif _TITLE_WORDS.search(title):
        t = 0.65
    elif job.get("match") == "adjacent":
        t = 0.35
    else:
        t = 0.15

    level = (job.get("fit") or {}).get("level")
    e = {"fits": 1.0, "stretch": 0.55, "senior": 0.1}.get(level, 0.6)
    if _SENIOR.search(title):
        e = min(e, 0.1)
    elif _SENIORISH.search(title) and me["exp"] < 4:
        e = min(e, 0.3)

    # India: you can work there. Remote with no other country named (or worldwide / APAC): likely
    # open to you. Remote in one country, or an office abroad: needs a visa, so it counts less.
    loc = job.get("location") or ""
    rest = re.sub(r"remote|hybrid|anywhere|worldwide|global|apac|asia|[\W\d_]+", " ", loc, flags=re.I).strip()
    if _INDIA.search(loc):
        where = 1.0
    elif (job.get("remote") or re.search(r"remote|anywhere|worldwide", loc, re.I)) and not rest:
        where = 0.85
    else:
        where = 0.3

    score = round(100 * (0.45 * skills + 0.20 * t + 0.20 * e + 0.15 * where))
    return {"score": max(0, min(100, score)), "skills": sorted(shared)[:8], "gaps": sorted(asked - me["skills"])[:8]}


def _jd_text(path) -> str:
    # No file lock: JD files are only ever replaced whole (store._atomic_write), and taking a lock for
    # each of thousands of files is what made the first scoring pass slow.
    try:
        return (json.loads(path.read_text(encoding="utf-8")) or {}).get("text") or ""
    except (OSError, ValueError):
        return ""


def scores_for(rows: list[dict]) -> dict[str, dict]:
    """Quick scores for these job rows (from jobs.list_jobs), computing only what's new or stale."""
    me = _me()
    with _lock:
        cache = store.read_json(SCORES, {}) or {}
        if cache.get("_fp") != me["fp"]:
            cache = {"_fp": me["fp"]}
        changed = False
        out = {}
        for r in rows:
            jid = r["id"]
            path = settings.JD_CACHE / f"{jid}.json"
            try:
                m = path.stat().st_mtime
            except OSError:
                m = 0.0
            fit_level = (r.get("fit") or {}).get("level")
            hit = cache.get(jid)
            if hit and hit.get("m") == m and hit.get("f") == fit_level:
                out[jid] = hit["s"]
                continue
            text = _jd_text(path) if m else ""
            s = quick_score(r, text, me)
            cache[jid] = {"m": m, "f": fit_level, "s": s}
            out[jid] = s
            changed = True
        if changed:
            store.update_json(SCORES, {}, lambda _: cache)
        return out


# ---------- AI grade ----------
_PROMPT = """You grade how well one job fits one candidate. Be strict and concrete.

Candidate CV:
{cv}

Candidate: {exp} years of experience; looking for: {roles}; locations: {locations}. In India the
candidate is authorized to work; anywhere else they need visa sponsorship.

Job: {title} at {company} ({location})
Job description:
{jd}

Return ONLY JSON: {{"grade": "A|B|C|D|F", "score": <0-100>, "summary": "<one sentence: why>",
"gaps": ["<what the job asks that the CV doesn't show>", "..."]}}
A = apply now, strong match. C = borderline. F = don't apply (wrong field, far too senior, or
can't work there)."""


def ai_grades() -> dict:
    return store.read_json(AI_GRADES, {}) or {}


def ai_grade(job: dict) -> dict:
    """Grade one job with Claude and save it. Raises claude_bridge.Stop when Claude can't answer until the
    user acts (not signed in, usage limit)."""
    from . import claude_bridge, jd
    text = (jd.ensure(job) or {}).get("text") or ""
    if len(text) < 200:
        raise RuntimeError("No job description for this posting, so it can't be graded")
    prof = store.read_yaml(settings.PROFILE) or {}
    cand = prof.get("candidate") or {}
    cv = settings.CV.read_text(encoding="utf-8") if settings.CV.exists() else ""
    prompt = _PROMPT.format(cv=cv[:5000], exp=cand.get("experience_years"), roles=cand.get("target_roles"),
                            locations=cand.get("locations"), title=job.get("title"), company=job.get("company"),
                            location=job.get("location") or "not stated", jd=text[:7000])
    m = re.search(r"\{.*\}", claude_bridge.complete([{"role": "user", "content": prompt}], model=GRADE_MODEL), re.S)
    if not m:
        raise RuntimeError("Claude's reply had no JSON object")
    data = json.loads(m.group(0))
    grade = str(data.get("grade") or "").strip().upper()[:1]
    if grade not in "ABCDF" or not grade:
        raise RuntimeError("The AI reply had no grade")
    try:
        sc = max(0, min(100, int(float(data.get("score") or 0))))
    except (TypeError, ValueError):
        sc = None
    out = {"grade": grade, "score": sc, "summary": str(data.get("summary") or "")[:300],
           "gaps": [str(g)[:120] for g in (data.get("gaps") or [])][:6], "at": datetime.now().isoformat(timespec="seconds")}
    store.update_json(AI_GRADES, {}, lambda g: {**g, job["id"]: out})
    return out


def grade_top(n: int | None = AI_GRADES_PER_DAY) -> dict:
    """AI-grade up to n (None = all) of the best-scored jobs that have no AI grade yet, GRADE_WORKERS at a
    time. Stops at Claude's usage limit or a lost sign-in; the next daily run carries on."""
    from concurrent.futures import ThreadPoolExecutor
    from . import claude_bridge, jobs
    graded = ai_grades()
    rows = [j for j in jobs.list_jobs() if j["in_scan"] and j["id"] not in graded and j.get("source") != "linkedin"
            and (j.get("pipeline") or {}).get("status") in (None, "to_apply")]
    rows.sort(key=lambda j: (j.get("match_score") or {}).get("score", 0), reverse=True)
    out, lock, stop = {"graded": 0, "failed": 0, "stopped": None}, threading.Lock(), threading.Event()

    def one(job: dict) -> None:
        for attempt in range(2):  # one retry: Claude sometimes gives no answer
            if stop.is_set():
                return
            try:
                ai_grade(job)
                with lock:
                    out["graded"] += 1
                return
            except claude_bridge.Stop as e:
                out["stopped"] = str(e)
                stop.set()
                return
            except Exception:  # noqa: BLE001 - no description, a reply without a grade, a timeout
                if attempt:
                    with lock:
                        out["failed"] += 1

    with ThreadPoolExecutor(GRADE_WORKERS) as pool:
        list(pool.map(one, rows[:n]))
    return out


def daily_grader() -> None:
    """Grade the top jobs once a day while the dashboard runs (first pass a minute after start)."""
    from . import tasks
    time.sleep(60)
    last = None
    while True:
        if last != date.today():
            last = date.today()
            tasks.start("grade", "daily", grade_top)
        time.sleep(600)
