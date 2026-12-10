import ast
import concurrent.futures
import os
import sys
import time
import importlib.util
import traceback
from typing import Dict, Any, List, Optional, Tuple
from backend.core.logger import app_logger


ALLOWED_SKILL_IMPORTS = {
    "math",
    "re",
    "json",
    "time",
    "datetime",
    "psutil",
    "os",
    "shutil",
    "pathlib",
    "collections",
    "statistics",
}

FORBIDDEN_SKILL_IMPORTS = {
    "subprocess",
    "winreg",
    "ctypes",
    "socket",
    "http",
    "urllib",
    "requests",
    "httpx",
    "aiohttp",
    "ftplib",
    "smtplib",
    "telnetlib",
    "importlib",
    "pty",
    "marshal",
    "pickle",
    "builtins",
    "codecs",
    "asyncio",
    "threading",
    "multiprocessing",
}

FORBIDDEN_SKILL_CALLS = {
    "eval",
    "exec",
    "compile",
    "__import__",
    "globals",
    "locals",
    "vars",
    "getattr",
    "setattr",
    "delattr",
    "breakpoint",
}

FORBIDDEN_SKILL_ATTRS = {
    "system",
    "popen",
    "popen2",
    "popen3",
    "popen4",
    "spawnl",
    "spawnle",
    "spawnlp",
    "spawnv",
    "spawnve",
    "spawnvp",
    "execl",
    "execle",
    "execv",
    "execve",
    "fork",
    "forkpty",
    "rmtree",
    "remove",
    "unlink",
    "rmdir",
    "removedirs",
    "kill",
    "killpg",
    "chmod",
    "chown",
}


def validate_skill_ast(code: str) -> Tuple[bool, str]:
    """Static AST security sandbox validating synthesized Python skills."""
    if not code or not code.strip():
        return False, "Empty skill code."
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return False, f"Syntax error at line {e.lineno}: {e.msg}"

    has_run = False
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "run":
            has_run = True

        elif isinstance(node, ast.Import):
            for alias in node.names:
                top_mod = alias.name.split(".")[0]
                if top_mod in FORBIDDEN_SKILL_IMPORTS or top_mod not in ALLOWED_SKILL_IMPORTS:
                    return False, f"Forbidden import '{alias.name}'."

        elif isinstance(node, ast.ImportFrom):
            top_mod = (node.module or "").split(".")[0]
            if not top_mod or top_mod in FORBIDDEN_SKILL_IMPORTS or top_mod not in ALLOWED_SKILL_IMPORTS:
                return False, f"Forbidden import from '{node.module}'."

        elif isinstance(node, ast.Attribute):
            if node.attr in FORBIDDEN_SKILL_ATTRS or (node.attr.startswith("__") and node.attr not in ("__name__", "__doc__")):
                return False, f"Forbidden attribute access '{node.attr}'."

        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                if node.func.id in FORBIDDEN_SKILL_CALLS:
                    return False, f"Forbidden builtin call '{node.func.id}()'."
                if node.func.id == "open":
                    # Allow only read-only open calls if mode is explicitly safe; reject write/append
                    mode_val = "r"
                    if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
                        mode_val = node.args[1].value
                    for kw in node.keywords:
                        if kw.arg == "mode" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                            mode_val = kw.value.value
                    if any(ch in mode_val for ch in ("w", "a", "x", "+")):
                        return False, "Writing files via open() is blocked in sandboxed skills."

    if not has_run:
        return False, "Skill must define entrypoint `def run(**kwargs):`."

    return True, "AST validation passed."


class HermesSkillEngine:
    """
    Hermes Procedural Closed-Loop Skill Engine.
    Discovers, AST-validates, stages (pending approval), executes, and synthesizes modular Python skills.
    Approved skills live in backend/skills/<skill_name>.py; pending synthesized skills live in backend/skills/pending/.
    """

    def __init__(self, skills_dir: Optional[str] = None):
        if not skills_dir:
            project_root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
            skills_dir = os.path.join(project_root, "backend", "skills")
        self.skills_dir = skills_dir
        self.pending_dir = os.path.join(self.skills_dir, "pending")
        os.makedirs(self.skills_dir, exist_ok=True)
        os.makedirs(self.pending_dir, exist_ok=True)
        self._ensure_starter_skills()

    def _ensure_starter_skills(self):
        # 1. System Telemetry Skill
        sys_skill = os.path.join(self.skills_dir, "system_telemetry.py")
        if not os.path.exists(sys_skill):
            with open(sys_skill, "w", encoding="utf-8") as f:
                f.write('''"""
Skill: system_telemetry
Description: Gathers real-time CPU, RAM, battery, and disk statistics.
"""
import psutil

def run(**kwargs):
    cpu = psutil.cpu_percent(interval=0.2)
    ram = psutil.virtual_memory().percent
    battery = psutil.sensors_battery()
    bat_pct = battery.percent if battery else None
    power_plugged = battery.power_plugged if battery else None
    
    return {
        "status": "SUCCESS",
        "cpu_percent": cpu,
        "ram_percent": ram,
        "battery_percent": bat_pct,
        "charging": power_plugged
    }
''')

        # 2. Desktop Quick Tidy Skill
        tidy_skill = os.path.join(self.skills_dir, "desktop_tidy.py")
        if not os.path.exists(tidy_skill):
            with open(tidy_skill, "w", encoding="utf-8") as f:
                f.write('''"""
Skill: desktop_tidy
Description: Scans the user desktop for unorganized files and categorizes them.
"""
import os

def run(target_dir=None, **kwargs):
    if not target_dir:
        target_dir = os.path.expanduser("~/Desktop")
    
    if not os.path.exists(target_dir):
        return {"status": "ERROR", "message": f"Directory not found: {target_dir}"}
        
    files = [f for f in os.listdir(target_dir) if os.path.isfile(os.path.join(target_dir, f))]
    extensions = {}
    for f in files:
        ext = os.path.splitext(f)[1].lower() or "no_ext"
        extensions[ext] = extensions.get(ext, 0) + 1
        
    return {
        "status": "SUCCESS",
        "total_files": len(files),
        "extension_breakdown": extensions,
        "preview": files[:8]
    }
''')

    def _read_skill_doc(self, path: str) -> str:
        doc = ""
        try:
            with open(path, "r", encoding="utf-8") as file:
                lines = file.readlines()
                collecting = False
                doc_lines = []
                for line in lines:
                    if '"""' in line or "'''" in line:
                        if collecting:
                            break
                        collecting = True
                        continue
                    if collecting:
                        doc_lines.append(line.strip())
                doc = " ".join(doc_lines)
        except Exception:
            pass
        return doc

    def list_skills(self, include_pending: bool = True) -> List[Dict[str, Any]]:
        """Scans skills and pending directories and returns metadata."""
        skills = []
        for f in sorted(os.listdir(self.skills_dir)):
            if f.endswith(".py") and not f.startswith("__"):
                name = f[:-3]
                path = os.path.join(self.skills_dir, f)
                doc = self._read_skill_doc(path)
                skills.append({
                    "name": name,
                    "file": f,
                    "status": "approved",
                    "description": doc or f"Custom executable skill: {name}"
                })
        if include_pending and os.path.isdir(self.pending_dir):
            for f in sorted(os.listdir(self.pending_dir)):
                if f.endswith(".py") and not f.startswith("__"):
                    name = f[:-3]
                    path = os.path.join(self.pending_dir, f)
                    doc = self._read_skill_doc(path)
                    skills.append({
                        "name": name,
                        "file": f,
                        "status": "pending",
                        "description": doc or f"Pending approval skill: {name}"
                    })
        return skills

    def execute_skill(self, name: str, timeout_seconds: float = 10.0, **kwargs) -> Dict[str, Any]:
        """Validates AST and executes an approved skill function run(**kwargs) with timeout."""
        safe_name = "".join(c for c in name if c.isalnum() or c == "_").lower()
        pending_file = os.path.join(self.pending_dir, f"{safe_name}.py")
        py_file = os.path.join(self.skills_dir, f"{safe_name}.py")

        if os.path.exists(pending_file) and not os.path.exists(py_file):
            return {
                "status": "PENDING_APPROVAL",
                "skill": safe_name,
                "message": f"Skill '{safe_name}' is pending manual approval before its first run.",
            }
        if not os.path.exists(py_file):
            return {"status": "ERROR", "message": f"Skill '{safe_name}' does not exist in {self.skills_dir}"}

        try:
            with open(py_file, "r", encoding="utf-8") as fh:
                src = fh.read()
            ok, reason = validate_skill_ast(src)
            if not ok:
                return {"status": "REJECTED", "skill": safe_name, "message": f"Blocked by AST sandbox: {reason}"}

            spec = importlib.util.spec_from_file_location(safe_name, py_file)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)

            if not hasattr(mod, "run"):
                return {"status": "ERROR", "message": f"Skill '{safe_name}' has no run() entrypoint."}

            start_t = time.time()
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                fut = pool.submit(mod.run, **kwargs)
                result = fut.result(timeout=timeout_seconds)
            duration_ms = int((time.time() - start_t) * 1000)

            app_logger.info(f"[SkillEngine] Skill '{safe_name}' executed in {duration_ms}ms.")
            return {
                "status": "SUCCESS",
                "skill": safe_name,
                "duration_ms": duration_ms,
                "result": result
            }
        except concurrent.futures.TimeoutError:
            return {"status": "ERROR", "skill": safe_name, "error": f"Skill timed out after {timeout_seconds}s"}
        except Exception as e:
            app_logger.error(f"[SkillEngine] Execution error in '{safe_name}': {e}")
            return {
                "status": "ERROR",
                "skill": safe_name,
                "error": str(e),
                "traceback": traceback.format_exc()
            }

    def synthesize_skill(self, name: str, code: str, description: str = "") -> Dict[str, Any]:
        """AST-validates synthesized code and stages it in backend/skills/pending/ until user approval."""
        safe_name = "".join(c for c in name if c.isalnum() or c == "_").lower()
        if not safe_name:
            return {"status": "ERROR", "message": "Invalid skill name."}

        header = f'''"""\nSkill: {safe_name}\nDescription: {description}\nAuto-synthesized by NOVA on {time.strftime("%Y-%m-%d %H:%M:%S")}\n"""\n\n'''
        full_code = header + code.strip() + "\n"

        ok, reason = validate_skill_ast(full_code)
        if not ok:
            app_logger.warning(f"[SkillEngine] Rejected unsafe synthesized skill '{safe_name}': {reason}")
            return {"status": "REJECTED", "skill": safe_name, "message": f"Rejected by AST safety sandbox: {reason}"}

        os.makedirs(self.pending_dir, exist_ok=True)
        pending_path = os.path.join(self.pending_dir, f"{safe_name}.py")
        try:
            with open(pending_path, "w", encoding="utf-8") as f:
                f.write(full_code)
            app_logger.info(f"[SkillEngine] Staged AST-verified skill awaiting approval: {safe_name}")
            return {
                "status": "PENDING_APPROVAL",
                "skill": safe_name,
                "path": pending_path,
                "requires_approval": True,
                "message": f"Skill '{safe_name}' passed AST check and awaits user approval.",
            }
        except Exception as e:
            return {"status": "ERROR", "message": str(e)}

    def approve_skill(self, name: str) -> Dict[str, Any]:
        """Re-validates and promotes a pending skill from pending/ to approved backend/skills/."""
        safe_name = "".join(c for c in name if c.isalnum() or c == "_").lower()
        pending_path = os.path.join(self.pending_dir, f"{safe_name}.py")
        if not os.path.exists(pending_path):
            return {"status": "ERROR", "message": f"No pending skill named '{safe_name}'."}

        with open(pending_path, "r", encoding="utf-8") as fh:
            src = fh.read()
        ok, reason = validate_skill_ast(src)
        if not ok:
            return {"status": "REJECTED", "skill": safe_name, "message": f"Cannot approve unsafe skill: {reason}"}

        approved_path = os.path.join(self.skills_dir, f"{safe_name}.py")
        os.replace(pending_path, approved_path)
        app_logger.info(f"[SkillEngine] Approved skill '{safe_name}' -> {approved_path}")
        return {"status": "APPROVED", "skill": safe_name, "path": approved_path}

    def reject_skill(self, name: str) -> Dict[str, Any]:
        """Deletes a pending unapproved skill."""
        safe_name = "".join(c for c in name if c.isalnum() or c == "_").lower()
        pending_path = os.path.join(self.pending_dir, f"{safe_name}.py")
        if os.path.exists(pending_path):
            os.remove(pending_path)
            return {"status": "REJECTED_AND_REMOVED", "skill": safe_name}
        return {"status": "ERROR", "message": f"Pending skill '{safe_name}' not found."}

skill_engine = HermesSkillEngine()
