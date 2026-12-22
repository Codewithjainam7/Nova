"""Autonomous Document Practical Engine for Lady Dimitrescu.

Reads a real practical/assignment document (.docx, .txt, .md) from Downloads/Documents,
detects its toolchain (Microsoft Excel COM, Android Studio Java/XML, or Python),
generates and validates the real deliverable, verifies it on disk, and opens it visibly.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.core.logger import app_logger
from backend.skydive.practical_runner import PracticalResult, skydive_runner, validate_script_ast
from backend.skydive.windows_control import focus_window_by_title

_SUPPORTED_EXTS = frozenset({".docx", ".txt", ".md"})
_DATASET_EXTS = frozenset({".xlsx", ".xls", ".csv"})

_STOP_WORDS = frozenset(
    {
        "run", "do", "perform", "execute", "open", "build", "make", "create", "complete",
        "solve", "this", "that", "the", "one", "now", "please", "can", "you", "tell",
        "dimitrescu", "dimistreu", "her", "to", "from", "in", "on", "folder", "downloads",
        "download", "documents", "document", "doc", "file", "and", "name", "call", "it",
        "as", "excel", "sheet", "dashboard", "see", "practical", "assignment", "again",
    }
)


def _search_roots() -> List[Path]:
    home = Path.home()
    candidates = [
        home / "Downloads" / "Documents",
        home / "Downloads",
        home / "Documents",
        home / "OneDrive" / "Documents",
        home / "Desktop",
    ]
    return [p for p in candidates if p.is_dir()]


def _tokenize(text: str) -> List[str]:
    return [t for t in re.split(r"[^a-z0-9]+", (text or "").lower()) if len(t) >= 2 and t not in _STOP_WORDS]


def find_practical_document(query: str) -> Optional[Path]:
    """Locate the best matching .docx/.txt/.md practical file in user Downloads/Documents folders."""
    q_low = (query or "").lower()
    # Extract any raw filename token like Practical_2_Pivot_Table_Dashboard
    raw_tokens = [t for t in re.split(r"[^a-z0-9]+", q_low) if len(t) >= 1 and t not in _STOP_WORDS]
    if not raw_tokens:
        raw_tokens = _tokenize(q_low)
    if not raw_tokens:
        return None

    # Keep numbers like "1", "2" when paired with "practical"
    want_nums = set(re.findall(r"\b(?:practical|prac|p)[ _-]*(\d+)\b", q_low))
    if not want_nums:
        want_nums = set(re.findall(r"\b(\d+)\b", q_low))

    best_score = 0
    best_path: Optional[Path] = None
    seen = set()

    for root in _search_roots():
        for dp, _, fns in os.walk(root):
            depth = dp.replace(str(root), "").count(os.sep)
            if depth > 2:
                continue
            for fn in fns:
                ext = Path(fn).suffix.lower()
                if ext not in _SUPPORTED_EXTS:
                    continue
                full = Path(dp) / fn
                if str(full).lower() in seen:
                    continue
                seen.add(str(full).lower())

                stem_low = full.stem.lower()
                stem_norm = re.sub(r"[^a-z0-9]+", " ", stem_low)
                score = 0
                for tok in raw_tokens:
                    if re.search(rf"\b{re.escape(tok)}\b", stem_norm):
                        score += 4
                    elif len(tok) >= 3 and tok in stem_low:
                        score += 2
                # Bonus for exact practical number match
                for num in want_nums:
                    if re.search(rf"(?:practical|prac|p)[ _-]*0*{re.escape(num)}\b", stem_low):
                        score += 6
                    elif re.search(rf"\b0*{re.escape(num)}\b", stem_norm):
                        score += 2
                # Slight preference for .docx over .txt/.md if tied
                if ext == ".docx":
                    score += 1
                # Avoid picking unrelated resume files unless explicitly asked
                if "resume" in stem_low and "resume" not in q_low:
                    continue

                if score > best_score:
                    best_score = score
                    best_path = full

    return best_path if best_score >= 4 else None


def read_document_text(doc_path: Path) -> str:
    """Extract clean readable text (paragraphs, tables, code snippets) with zero external dependencies."""
    ext = doc_path.suffix.lower()
    if ext in (".txt", ".md"):
        return doc_path.read_text(encoding="utf-8", errors="replace").replace("\uec03", "").replace("\uec02", "")

    if ext == ".docx":
        with zipfile.ZipFile(doc_path) as z:
            xml_bytes = z.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        lines: List[str] = []
        for elem in root.iter():
            tag = elem.tag.split("}")[-1]
            if tag == "p":
                txt = "".join(t.text or "" for t in elem.findall(".//w:t", ns)).strip()
                txt = txt.replace("\uec03", "").replace("\uec02", "")
                if txt:
                    lines.append(txt)
            elif tag == "tbl":
                lines.append("[TABLE]")
                for row in elem.findall(".//w:tr", ns):
                    cells = [
                        "".join(t.text or "" for t in c.findall(".//w:t", ns)).strip()
                        for c in row.findall("./w:tc", ns)
                    ]
                    if any(cells):
                        lines.append(" | ".join(cells))
                lines.append("[/TABLE]")
        return "\n".join(lines)

    raise ValueError(f"Unsupported document type: {ext}")


def classify_practical(text: str, doc_path: Path) -> str:
    """Determine practical toolchain: 'excel', 'android', or 'python'."""
    low = (text + "\n" + doc_path.stem).lower()
    if any(k in low for k in ("android studio", "activity_main.xml", "mainactivity.java", "setcontentview", "findviewbyid")):
        return "android"
    if any(k in low for k in ("microsoft excel", "pivot table", "pivottable", "slicer", ".xlsx", "excel dashboard")):
        return "excel"
    return "python"


def _extract_custom_output_name(goal: str, text: str, default_ext: str = ".xlsx") -> Optional[str]:
    """Extract requested output name from user phrasing ('name the excel X') or doc ('Save the file as X.xlsx')."""
    g = (goal or "").strip()
    m_user = re.search(
        r"\b(?:name|call|save)\s+(?:the\s+|it\s+|this\s+)?(?:excel|file|workbook|dashboard|output|project|app)?\s*(?:as\s+)?([a-zA-Z0-9][a-zA-Z0-9 _.-]{1,48}?)(?:\.(?:xlsx|py))?$",
        g,
        flags=re.IGNORECASE,
    )
    if m_user:
        nm = m_user.group(1).strip().strip("'\"")
        if nm and nm.lower() not in ("it", "excel", "file", "dashboard", "practical"):
            return nm if nm.lower().endswith(default_ext) else f"{nm}{default_ext}"

    m_doc = re.search(r"save\s+(?:the\s+)?(?:file|workbook|dashboard)\s+as\s+['\"]?([a-zA-Z0-9 _.-]+\.xlsx)['\"]?", text, flags=re.IGNORECASE)
    if m_doc:
        return m_doc.group(1).strip()
    return None


def _find_dataset_file(text: str, doc_dir: Path) -> Optional[Path]:
    """Locate referenced .xlsx/.csv dataset in the document folder or Downloads."""
    refs = re.findall(r"([a-zA-Z0-9 _.-]+\.(?:xlsx|xls|csv))", text, flags=re.IGNORECASE)
    search_dirs = [doc_dir, doc_dir.parent, Path.home() / "Downloads" / "Documents", Path.home() / "Downloads"]
    for ref in refs:
        ref_clean = ref.strip().strip("'\"")
        if "dashboard" in ref_clean.lower():
            continue
        for d in search_dirs:
            if not d.is_dir():
                continue
            cand = d / ref_clean
            if cand.is_file():
                return cand
    return None


def _inspect_excel_schema(xlsx_path: Path) -> Dict[str, Any]:
    """Read sheet names, row/col counts, and sample rows using Excel COM."""
    code = f"""
import json, win32com.client as win32
xl = win32.DispatchEx("Excel.Application")
xl.Visible = False
xl.DisplayAlerts = False
try:
    wb = xl.Workbooks.Open({str(xlsx_path)!r}, ReadOnly=True)
    sheets = [s.Name for s in wb.Sheets]
    ws = wb.Sheets(sheets[0])
    ur = ws.UsedRange
    vals = ur.Value
    sample = [[str(x) for x in r] for r in (vals[:6] if vals else [])]
    print(json.dumps({{"sheets": sheets, "rows": ur.Rows.Count, "cols": ur.Columns.Count, "sample": sample}}))
    wb.Close(False)
finally:
    xl.Quit()
"""
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise RuntimeError(f"Excel schema read failed: {(r.stderr or r.stdout)[:300]}")
    for line in reversed((r.stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)
    raise RuntimeError("Could not parse Excel schema output.")


def _extract_python_code(raw: str) -> str:
    txt = (raw or "").strip()
    m = re.search(r"```(?:python)?\s*\n(.*?)```", txt, flags=re.IGNORECASE | re.DOTALL)
    return (m.group(1) if m else txt).strip()


async def _run_excel_practical(
    doc_path: Path,
    doc_text: str,
    goal: str,
    pm: Any,
    open_output: bool = True,
) -> PracticalResult:
    dataset = _find_dataset_file(doc_text, doc_path.parent)
    if not dataset:
        return PracticalResult(
            ok=False,
            summary=f"Read '{doc_path.name}', but could not find its companion Excel/CSV dataset in '{doc_path.parent}'.",
            verification_notes=["Dataset lookup failed"],
        )

    out_name = _extract_custom_output_name(goal, doc_text, ".xlsx") or f"{dataset.stem}_Dashboard.xlsx"
    out_path = doc_path.parent / out_name
    schema = await asyncio.to_thread(_inspect_excel_schema, dataset)

    prompt = (
        "Write a single complete, error-free Python script using `win32com.client` (Microsoft Excel COM) "
        "to execute the following practical instructions EXACTLY.\n"
        f"- Source workbook: {str(dataset)!r}\n"
        f"- Source schema: {json.dumps(schema)}\n"
        f"- Output workbook path: {str(out_path)!r}\n"
        f"- Open Excel visibly maximized at the end: {bool(open_output)!r}\n\n"
        "Requirements:\n"
        "1. Use `xl = win32.DispatchEx('Excel.Application')`, `xl.DisplayAlerts = False`, `xl.Visible = "
        f"{bool(open_output)!r}`.\n"
        "2. Build every requested Pivot Table (`PivotCaches().Create(SourceType=1, SourceData=src_range)`), "
        "Pivot Chart (`xlColumnClustered=51`, `xlPie=5`), KPI formulas, and Slicers (`SlicerCaches.Add2`, linking to ALL PivotTables).\n"
        "3. Save with `wb.SaveAs(OUT, FileFormat=51)` (remove old OUT first if it exists).\n"
        "4. Print a short verification summary of sheets, PivotTables, Charts, and Slicers.\n"
        "5. Do NOT import subprocess, ctypes, winreg, or socket. Output raw Python code ONLY.\n\n"
        f"Practical Document:\n{doc_text[:6000]}"
    )

    from backend.providers.schema import CognitiveDomain, GenerationRequest, Message, Role

    req = GenerationRequest(
        messages=[
            Message(role=Role.SYSTEM, content="You are an expert Windows Excel COM automation engineer. Output valid Python code only."),
            Message(role=Role.USER, content=prompt),
        ],
        temperature=0.0,
        max_tokens=2800,
        cognitive_domain=CognitiveDomain.DEEP_PLANNING,
        timeout=35.0,
        retry_count=1,
    )
    resp = await pm.generate(req)
    script_src = _extract_python_code(resp.content or "")
    ok_ast, ast_msg = validate_script_ast(script_src)
    if not ok_ast:
        return PracticalResult(ok=False, summary=ast_msg, verification_notes=[ast_msg])

    work_dir = Path(__file__).resolve().parents[2] / "workspace" / "skydive" / "practicals"
    work_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", out_path.stem)[:40]
    script_path = work_dir / f"{safe_stem}.py"
    script_path.write_text(script_src, encoding="utf-8")

    proc = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, str(script_path)],
        capture_output=True,
        text=True,
        timeout=90,
    )
    # 1-shot automatic fix retry if generated Excel COM script throws a runtime error
    if proc.returncode != 0 or not out_path.exists():
        first_err = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[:1200]
        app_logger.warning(f"[DocPractical] Excel script attempt 1 failed, retrying once with traceback: {first_err[:200]}")
        retry_req = GenerationRequest(
            messages=[
                Message(role=Role.SYSTEM, content="You are an expert Windows Excel COM automation engineer. Fix the Python script and output raw Python code ONLY."),
                Message(
                    role=Role.USER,
                    content=(
                        f"Your previous Excel COM script failed with:\n{first_err}\n\n"
                        f"Previous script:\n{script_src[:4000]}\n\n"
                        f"Return a corrected complete Python script that saves {str(out_path)!r} cleanly."
                    ),
                ),
            ],
            temperature=0.0,
            max_tokens=2800,
            cognitive_domain=CognitiveDomain.DEEP_PLANNING,
            timeout=35.0,
            retry_count=0,
        )
        try:
            retry_resp = await pm.generate(retry_req)
            fixed_src = _extract_python_code(retry_resp.content or "")
            ok_ast2, ast_msg2 = validate_script_ast(fixed_src)
            if ok_ast2 and fixed_src:
                script_src = fixed_src
                ast_msg = ast_msg2
                script_path.write_text(script_src, encoding="utf-8")
                proc = await asyncio.to_thread(
                    subprocess.run,
                    [sys.executable, str(script_path)],
                    capture_output=True,
                    text=True,
                    timeout=90,
                )
        except Exception as retry_exc:
            app_logger.debug(f"[DocPractical] Excel retry skipped: {retry_exc}")

    if proc.returncode != 0 or not out_path.exists():
        err_snip = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[:500]
        return PracticalResult(
            ok=False,
            summary=f"Excel practical script failed (exit={proc.returncode}): {err_snip}",
            artifacts=[str(script_path)],
            stdout=proc.stdout or "",
            stderr=proc.stderr or "",
            returncode=proc.returncode,
            verification_notes=[ast_msg, f"Missing output: {out_path.name}" if not out_path.exists() else f"exit={proc.returncode}"],
        )

    if open_output:
        await asyncio.sleep(0.4)
        await asyncio.to_thread(focus_window_by_title, out_path.stem)

    return PracticalResult(
        ok=True,
        summary=f"Built and opened Excel practical '{out_path.name}' ({out_path.stat().st_size} bytes).",
        artifacts=[str(out_path), str(script_path)],
        stdout=(proc.stdout or "")[:1000],
        stderr=(proc.stderr or "")[:400],
        returncode=0,
        verification_notes=[ast_msg, f"Verified output exists: {out_path}", f"Dataset: {dataset.name}"],
    )


def _extract_android_sources(doc_text: str) -> Tuple[str, str, str]:
    """Extract (package_name, activity_main_xml, main_activity_java) matching the exact XML root tag."""
    xml_code = ""
    m_head = re.search(r"<\?xml\s+version=[^>]*\?>\s*<([A-Za-z0-9_.:]+)\b", doc_text)
    if m_head:
        root_tag = m_head.group(1)
        start_idx = m_head.start()
        close_tag = f"</{root_tag}>"
        end_idx = doc_text.find(close_tag, m_head.end())
        if end_idx != -1:
            xml_code = doc_text[start_idx : end_idx + len(close_tag)].strip()

    # Java block
    m_java = re.search(r"(package\s+([a-zA-Z0-9_.]+)\s*;[\s\S]*?public\s+class\s+\w+[\s\S]*)", doc_text)
    pkg = m_java.group(2).strip() if m_java else "com.example.practicalapp"
    java_code = m_java.group(1).strip() if m_java else ""
    if java_code and "}" in java_code:
        last_b = java_code.rfind("}")
        java_code = java_code[: last_b + 1].strip()
    return pkg, xml_code, java_code


def _detect_android_sdk() -> Optional[Path]:
    sdk = Path.home() / "AppData" / "Local" / "Android" / "Sdk"
    return sdk if sdk.is_dir() else None


def _find_android_studio_jbr() -> Optional[Path]:
    jbr = Path(r"C:\Program Files\Android\Android Studio\jbr")
    return jbr if (jbr / "bin" / "java.exe").is_file() else None


def _find_gradle_bin(proj_dir: Path) -> Optional[Path]:
    """Use project gradlew.bat if present, otherwise reuse Android Studio's cached Gradle dist."""
    gw = proj_dir / "gradlew.bat"
    if gw.is_file():
        return gw
    dists = Path.home() / ".gradle" / "wrapper" / "dists"
    if dists.is_dir():
        hits = sorted(dists.glob("gradle-*-bin/*/*/bin/gradle.bat"), reverse=True)
        if hits:
            return hits[0]
    return None


def _build_and_launch_android(proj_dir: Path, pkg: str, sdk: Optional[Path]) -> Dict[str, Any]:
    """Build :app:assembleDebug and auto-install/launch on a running Android emulator (emulator-*)."""
    info: Dict[str, Any] = {"apk_built": False, "apk_path": "", "emulator": "", "installed": False, "launched": False, "error": ""}
    gradle_bin = _find_gradle_bin(proj_dir)
    if not gradle_bin:
        info["error"] = "No gradlew.bat or cached Gradle binary found."
        return info

    env = dict(os.environ)
    jbr = _find_android_studio_jbr()
    if jbr and not env.get("JAVA_HOME"):
        env["JAVA_HOME"] = str(jbr)
    cflags = 0x08000000 if os.name == "nt" else 0

    try:
        rg = subprocess.run(
            [str(gradle_bin), ":app:assembleDebug"],
            cwd=str(proj_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
            creationflags=cflags,
        )
        apk = proj_dir / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"
        if rg.returncode != 0 or not apk.is_file():
            info["error"] = ((rg.stderr or "") + (rg.stdout or "")).strip()[-300:]
            return info
        info["apk_built"] = True
        info["apk_path"] = str(apk)
    except Exception as exc:
        info["error"] = str(exc)
        return info

    if not sdk:
        return info
    adb = sdk / "platform-tools" / "adb.exe"
    if not adb.is_file():
        return info

    try:
        rd = subprocess.run([str(adb), "devices"], capture_output=True, text=True, timeout=10, creationflags=cflags)
        emulators = [
            line.split("\t")[0].strip()
            for line in (rd.stdout or "").splitlines()[1:]
            if "\tdevice" in line and line.strip().startswith("emulator-")
        ]
        if not emulators:
            return info
        emu = emulators[0]
        info["emulator"] = emu

        ri = subprocess.run([str(adb), "-s", emu, "install", "-r", str(apk)], capture_output=True, text=True, timeout=45, creationflags=cflags)
        if ri.returncode == 0 and "success" in (ri.stdout or "").lower():
            info["installed"] = True
            rl = subprocess.run(
                [str(adb), "-s", emu, "shell", "am", "start", "-n", f"{pkg}/.MainActivity"],
                capture_output=True,
                text=True,
                timeout=20,
                creationflags=cflags,
            )
            info["launched"] = (rl.returncode == 0 and "error" not in (rl.stderr or "").lower())
        else:
            info["error"] = (ri.stderr or ri.stdout or "").strip()[:200]
    except Exception as exc:
        info["error"] = str(exc)
    return info


def _run_android_practical(doc_path: Path, doc_text: str, goal: str = "", open_output: bool = True) -> PracticalResult:
    """Scaffold a real Android Studio project from extracted XML + Java code and open it in Android Studio."""
    pkg, xml_code, java_code = _extract_android_sources(doc_text)
    if not xml_code or not java_code:
        return PracticalResult(
            ok=False,
            summary=f"Read '{doc_path.name}', but could not find complete activity_main.xml and MainActivity.java source blocks.",
            verification_notes=[f"xml_found={bool(xml_code)}", f"java_found={bool(java_code)}"],
        )

    custom_nm = _extract_custom_output_name(goal, doc_text, "")
    if custom_nm and not custom_nm.lower().endswith(".xlsx"):
        app_name = re.sub(r"[^a-zA-Z0-9_-]+", "", custom_nm.replace(" ", "_")).strip("_-") or "PracticalApp"
    else:
        app_name = pkg.split(".")[-1].replace("_", " ").title().replace(" ", "") or "PracticalApp"
    proj_dir = Path.home() / "AndroidStudioProjects" / app_name
    pkg_dir = proj_dir / "app" / "src" / "main" / "java" / Path(*pkg.split("."))
    layout_dir = proj_dir / "app" / "src" / "main" / "res" / "layout"
    values_dir = proj_dir / "app" / "src" / "main" / "res" / "values"

    pkg_dir.mkdir(parents=True, exist_ok=True)
    layout_dir.mkdir(parents=True, exist_ok=True)
    values_dir.mkdir(parents=True, exist_ok=True)

    (layout_dir / "activity_main.xml").write_text(xml_code + "\n", encoding="utf-8")
    (pkg_dir / "MainActivity.java").write_text(java_code + "\n", encoding="utf-8")
    (values_dir / "strings.xml").write_text(
        f'<resources>\n    <string name="app_name">{app_name}</string>\n</resources>\n',
        encoding="utf-8",
    )
    (proj_dir / "app" / "src" / "main" / "AndroidManifest.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android">\n'
        f'    <application android:allowBackup="true" android:label="@string/app_name" '
        'android:theme="@android:style/Theme.Material.Light.NoActionBar">\n'
        '        <activity android:name=".MainActivity" android:exported="true">\n'
        '            <intent-filter>\n'
        '                <action android:name="android.intent.action.MAIN" />\n'
        '                <category android:name="android.intent.category.LAUNCHER" />\n'
        '            </intent-filter>\n'
        '        </activity>\n'
        '    </application>\n'
        '</manifest>\n',
        encoding="utf-8",
    )
    (proj_dir / "settings.gradle").write_text(
        'pluginManagement {\n'
        '    repositories { google(); mavenCentral(); gradlePluginPortal() }\n'
        '}\n'
        'dependencyResolutionManagement {\n'
        '    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)\n'
        '    repositories { google(); mavenCentral() }\n'
        '}\n'
        f'rootProject.name = "{app_name}"\n'
        'include(":app")\n',
        encoding="utf-8",
    )
    (proj_dir / "build.gradle").write_text(
        'plugins {\n    id "com.android.application" version "8.9.1" apply false\n}\n',
        encoding="utf-8",
    )
    (proj_dir / "app" / "build.gradle").write_text(
        'plugins {\n    id "com.android.application"\n}\n'
        'android {\n'
        f'    namespace "{pkg}"\n'
        '    compileSdk 35\n'
        '    defaultConfig {\n'
        f'        applicationId "{pkg}"\n'
        '        minSdk 24\n'
        '        targetSdk 35\n'
        '        versionCode 1\n'
        '        versionName "1.0"\n'
        '    }\n'
        '    compileOptions {\n'
        '        sourceCompatibility JavaVersion.VERSION_11\n'
        '        targetCompatibility JavaVersion.VERSION_11\n'
        '    }\n'
        '}\n',
        encoding="utf-8",
    )
    sdk = _detect_android_sdk()
    if sdk:
        sdk_esc = str(sdk).replace("\\", "\\\\")
        (proj_dir / "local.properties").write_text(f"sdk.dir={sdk_esc}\n", encoding="utf-8")

    # Auto-build APK and deploy to running emulator (never touches physical phone unprompted!)
    build_info = _build_and_launch_android(proj_dir, pkg, sdk) if open_output else {
        "apk_built": False, "apk_path": "", "emulator": "", "installed": False, "launched": False, "error": ""
    }

    studio = Path(r"C:\Program Files\Android\Android Studio\bin\studio64.exe")
    opened = False
    if open_output and studio.is_file():
        try:
            cflags = 0x00000008 | 0x00000200 | 0x08000000 if os.name == "nt" else 0
            subprocess.Popen([str(studio), str(proj_dir)], creationflags=cflags, close_fds=True)
            opened = True
        except Exception as exc:
            app_logger.warning(f"[DocPractical] Could not launch Android Studio: {exc}")

    artifacts = [
        str(proj_dir),
        str(layout_dir / "activity_main.xml"),
        str(pkg_dir / "MainActivity.java"),
    ]
    if build_info.get("apk_path"):
        artifacts.append(str(build_info["apk_path"]))

    parts = [f"Scaffolded Android project '{app_name}' ({pkg})"]
    if build_info.get("launched"):
        parts.append(f"built APK, and launched it on {build_info['emulator']}")
    elif build_info.get("apk_built"):
        parts.append("and built debug APK")
    if opened:
        parts.append("opened Android Studio")

    notes = [
        f"Package: {pkg}",
        f"SDK configured: {bool(sdk)}",
        f"APK built: {build_info.get('apk_built', False)}",
        f"Installed on emulator: {build_info.get('installed', False)} ({build_info.get('emulator') or 'none'})",
        f"Launched: {build_info.get('launched', False)}",
        f"Android Studio launched: {opened}",
    ]
    if build_info.get("error"):
        notes.append(f"Build note: {build_info['error'][:160]}")

    return PracticalResult(
        ok=True,
        summary=", ".join(parts) + ".",
        artifacts=artifacts,
        returncode=0,
        verification_notes=notes,
    )


async def generate_and_run_android_practical(
    goal: str,
    *,
    provider_manager: Any,
    open_output: bool = True,
) -> PracticalResult:
    """Dynamically generate a real standalone Android Studio (Java + XML) project from a spoken/typed request,
    compile :app:assembleDebug, install & launch on a running emulator, and open Android Studio."""
    if provider_manager is None:
        return PracticalResult(ok=False, summary="AI provider unavailable to generate Android project.")

    from backend.providers.schema import CognitiveDomain, GenerationRequest, Message, Role

    sys_prompt = (
        "You are an expert Android Studio (Java + XML) developer. "
        "Generate a COMPLETE, COMPILABLE, minimal standalone Android app using ONLY standard Android SDK classes "
        "(android.app.Activity, android.os.Bundle, android.view.View, android.widget.*, android.media.* — NO AndroidX, NO AppCompat, NO Kotlin, NO external dependencies). "
        "The app must have a clean modern dark/light UI, work immediately when launched on an API 35/37 emulator without crashing or requiring missing res/raw files "
        "(for audio/media players, generate a clean synthesized WAV tone file or ToneGenerator / MediaPlayer fallback so Play/Pause/Stop actually works cleanly!). "
        "Output EXACTLY ONE JSON object (no markdown fences) with keys:\n"
        '{"app_name": "SimpleCamelName", "package": "com.example.simplelower", "activity_main_xml": "<?xml version=\\"1.0\\" encoding=\\"utf-8\\"?>...", "main_activity_java": "package com.example.simplelower; ..."}'
    )
    req = GenerationRequest(
        messages=[
            Message(role=Role.SYSTEM, content=sys_prompt),
            Message(role=Role.USER, content=f"Build this Android Studio practical app: {goal}"),
        ],
        temperature=0.1,
        max_tokens=3200,
        cognitive_domain=CognitiveDomain.DEEP_PLANNING,
        json_mode=True,
        timeout=45.0,
        retry_count=1,
    )
    resp = await provider_manager.generate(req)
    raw = (resp.content or "").strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        spec = json.loads(raw)
    except Exception:
        m_json = re.search(r"\{.*\}", raw, flags=re.DOTALL)
        if not m_json:
            return PracticalResult(ok=False, summary=f"Android code generator did not return valid JSON for '{goal}'.")
        spec = json.loads(m_json.group(0))

    raw_name = str(spec.get("app_name") or "AndroidPractical").strip()
    custom_nm = _extract_custom_output_name(goal, "", "")
    if custom_nm and not custom_nm.lower().endswith(".xlsx"):
        raw_name = custom_nm
    app_name = re.sub(r"[^a-zA-Z0-9_]+", "", raw_name.replace(" ", "_")).strip("_") or "AndroidPractical"
    pkg = re.sub(r"[^a-zA-Z0-9_.]+", "", str(spec.get("package") or f"com.example.{app_name.lower()}")).strip(".") or f"com.example.{app_name.lower()}"
    xml_code = str(spec.get("activity_main_xml") or "").strip()
    java_code = str(spec.get("main_activity_java") or "").strip()
    if '\\"' in xml_code and 'version=\\"' in xml_code:
        xml_code = xml_code.replace('\\"', '"').replace("\\n", "\n")
    if '\\"' in java_code:
        java_code = java_code.replace('\\"', '"').replace("\\n", "\n")
    if not xml_code or not java_code:
        return PracticalResult(ok=False, summary="Generated Android spec was missing activity_main.xml or MainActivity.java.")

    # Normalize malformed XML declarations from LLMs (e.g. single quotes or extra escapes)
    xml_code = re.sub(r"<\?xml\s+[^?]*\?>", '<?xml version="1.0" encoding="utf-8"?>', xml_code, count=1).strip()
    if not xml_code.startswith("<?xml"):
        xml_code = '<?xml version="1.0" encoding="utf-8"?>\n' + xml_code
    try:
        ET.fromstring(xml_code)
    except Exception as exc:
        return PracticalResult(ok=False, summary=f"Generated activity_main.xml was malformed: {exc}")

    synth_doc = f"{xml_code}\n\n{java_code}"
    return await asyncio.to_thread(_run_android_practical, Path(f"{app_name}.docx"), synth_doc, f"name the project {app_name}", open_output)


async def execute_document_practical(
    goal: str,
    *,
    provider_manager: Any = None,
    open_output: bool = True,
    explicit_doc_path: Optional[str] = None,
) -> PracticalResult:
    """End-to-end autonomous document practical runner for Dimitrescu."""
    doc_path = Path(explicit_doc_path) if explicit_doc_path else find_practical_document(goal)
    if not doc_path or not doc_path.is_file():
        return PracticalResult(
            ok=False,
            summary=f"Could not find a matching practical document in Downloads/Documents for '{goal}'.",
            verification_notes=["No document matched"],
        )

    try:
        doc_text = read_document_text(doc_path)
    except Exception as exc:
        return PracticalResult(ok=False, summary=f"Failed reading '{doc_path.name}': {exc}")

    kind = classify_practical(doc_text, doc_path)
    app_logger.info(f"[DocPractical] Matched '{doc_path}' -> kind={kind}")

    if kind == "android":
        return await asyncio.to_thread(_run_android_practical, doc_path, doc_text, goal, open_output)

    if kind == "excel":
        if provider_manager is None:
            return PracticalResult(ok=False, summary="AI provider unavailable to generate Excel automation script.")
        return await _run_excel_practical(doc_path, doc_text, goal, provider_manager, open_output)

    # Python fallback
    if provider_manager is None:
        return PracticalResult(ok=False, summary="AI provider unavailable to generate Python practical script.")
    from backend.providers.schema import CognitiveDomain, GenerationRequest, Message, Role

    req = GenerationRequest(
        messages=[
            Message(role=Role.SYSTEM, content="Generate a single clean Python script implementing the requested practical. Output raw Python code only."),
            Message(role=Role.USER, content=f"Task: {goal}\n\nDocument:\n{doc_text[:6000]}"),
        ],
        temperature=0.0,
        max_tokens=1800,
        cognitive_domain=CognitiveDomain.DEEP_PLANNING,
        timeout=30.0,
        retry_count=1,
    )
    resp = await provider_manager.generate(req)
    code = _extract_python_code(resp.content or "")
    return await asyncio.to_thread(skydive_runner.execute_python_practical, doc_path.stem, code, str(doc_path.parent))
