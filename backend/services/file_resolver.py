"""
File Resolver Service for ADA.
Searches user workspace, Antigravity project roots, Downloads, Documents, and Desktop
to locate referenced files (e.g. resumes, project PDFs, scripts, spreadsheets, reports)
by fuzzy keyword + folder alias matching and recency sorting.
"""

import os
import re
from typing import Optional, Dict, Any, List


def _load_named_folders() -> Dict[str, str]:
    """Loads named project/folder aliases from ProfileStore if available."""
    try:
        from backend.memory.profile_store import profile_store
        return profile_store.get_folders()
    except Exception:
        return {}


def find_latest_user_file(query_text: str) -> Optional[Dict[str, Any]]:
    """
    Searches user directories and registered project roots (Antigravity Projects, Downloads,
    Documents, Desktop, Workspace) for a file matching the query description
    (e.g. "devisri resume", "envirolink expo script pdf", "latest resume"),
    sorted by matching relevance and recency (modification time).
    """
    q_low = (query_text or "").lower()
    named_folders = _load_named_folders()

    prioritized_dirs: List[str] = []
    for alias, folder_path in sorted(named_folders.items(), key=lambda kv: len(kv[0]), reverse=True):
        if alias in q_low and os.path.exists(folder_path):
            prioritized_dirs.append(folder_path)

    default_dirs = [
        r"D:\ANTIGRAVITY PROJECTS",
        os.path.expanduser(r"~\Downloads"),
        os.path.expanduser(r"~\Documents"),
        r"C:\Users\Jainam\Downloads\Documents",
        r"C:\Users\Jainam\OneDrive\Documents",
        r"C:\Users\Jainam\OneDrive\Desktop",
        os.path.expanduser(r"~\Desktop"),
        r"D:\ANTIGRAVITY PROJECTS\Transfer_To_New_Laptop\NOVA_AI\workspace",
    ]

    search_dirs: List[str] = []
    for d in prioritized_dirs + default_dirs:
        norm = os.path.normcase(os.path.normpath(d))
        if norm not in {os.path.normcase(os.path.normpath(x)) for x in search_dirs}:
            search_dirs.append(d)

    # Clean query into meaningful file/subject tokens (strip routing/noise words)
    clean = re.sub(
        r'\b(?:can|u|you|open|upload|send|share|forward|transfer|locate|find|the|latest|one|and|also|keep|it|its|located|i|want|to|work|my|file|document|folder|projects?|for|me|in|on|with|antigravity|now|only|fast|quickly|chrome|docs|whatsapp|instagram|telegram|mobile|phone|group|there|bakcgorund|background|not|screen|meant|that|bro|ada|she|shuld|should|happens|ggoel|google|docu|docushe|upoaded|uploaded|just|like|instead|raw|browser|broswer|view|viewing|opening|oepning|mca)\b',
        ' ',
        query_text,
        flags=re.IGNORECASE,
    )
    ext_hint: Optional[str] = None
    for ext_word, ext_val in [("pdf", ".pdf"), ("docx", ".docx"), ("word", ".docx"), ("xlsx", ".xlsx"), ("csv", ".csv"), ("txt", ".txt"), ("png", ".png"), ("jpg", ".jpg")]:
        if re.search(r'\b' + ext_word + r'\b', q_low):
            ext_hint = ext_val
            break

    tokens = [w.lower().strip(".,!?\"'") for w in clean.split() if len(w.strip(".,!?\"'")) > 1 and w.lower().strip(".,!?\"'") not in {"pdf", "docx", "doc", "xlsx", "csv"}]

    is_resume_query = any(k in q_low for k in ["resume", "cv", "biodata", "devisri", "devi"])
    is_docs_target = any(k in q_low for k in ["docs", "doc", "word", "docx", "google doc", "upload"])

    allowed_exts = {
        ".pdf", ".docx", ".doc", ".txt", ".xlsx", ".xls", ".pptx", ".ppt",
        ".csv", ".png", ".jpg", ".jpeg", ".md", ".json", ".zip"
    }

    scored_files: List[Dict[str, Any]] = []
    seen = set()

    for idx, sdir in enumerate(search_dirs):
        if not os.path.exists(sdir):
            continue
        is_prioritized_dir = idx < len(prioritized_dirs)
        try:
            for root, dirs, files in os.walk(sdir):
                rel = os.path.relpath(root, sdir)
                if rel != "." and len(rel.split(os.sep)) > 3:
                    dirs[:] = []
                    continue
                if any(skip in root.lower() for skip in [".git", "node_modules", ".venv", "__pycache__", "appdata", "\\target", "\\dist", "\\build"]):
                    dirs[:] = []
                    continue

                root_low = root.lower()
                for fname in files:
                    fpath = os.path.join(root, fname)
                    if fpath in seen or not os.path.isfile(fpath):
                        continue
                    seen.add(fpath)

                    fname_lower = fname.lower()
                    fname_norm = re.sub(r'[-_.]', ' ', fname_lower)
                    ext = os.path.splitext(fname)[1].lower()
                    if ext not in allowed_exts:
                        continue

                    score = 0
                    matched_toks = 0
                    for tok in tokens:
                        if tok in fname_lower:
                            score += 12
                            matched_toks += 1
                            if f"_{tok}" in fname_lower or f"-{tok}" in fname_lower or f" {tok}" in fname_norm or fname_lower.startswith(tok):
                                score += 6
                        elif tok in root_low:
                            score += 5
                            matched_toks += 1

                    # Reward files that match nearly every subject token in filename/path
                    if tokens and matched_toks == len(tokens):
                        score += 15

                    if is_prioritized_dir and score > 0:
                        score += 10

                    if ext_hint and ext == ext_hint and score > 0:
                        score += 15

                    if is_resume_query:
                        if "resume" in fname_lower or "cv" in fname_lower:
                            score += 8
                        if "devisri" in q_low and "devisri" in fname_lower:
                            score += 20
                        elif "devi" in q_low and "devi" in fname_lower:
                            score += 15

                    if is_resume_query and ext in [".pdf", ".docx"]:
                        score += 5
                        if is_docs_target and ext == ".docx":
                            score += 15

                    if score > 0:
                        try:
                            mtime = os.path.getmtime(fpath)
                            scored_files.append({
                                "score": score,
                                "mtime": mtime,
                                "path": fpath,
                                "filename": fname,
                                "extension": ext,
                            })
                        except Exception:
                            pass
        except Exception:
            continue

    if not scored_files:
        return None

    scored_files.sort(key=lambda x: (x["score"], x["mtime"]), reverse=True)
    return scored_files[0]
