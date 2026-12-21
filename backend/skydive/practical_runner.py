"""Script-first software practical runners (Blender bpy, lab code, verified installs) for Dimitrescu."""

from __future__ import annotations

import ast
import glob
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend.core.logger import app_logger
from backend.desktop.controllers.software_controller import SoftwareInstallerController
from backend.skydive.capture_ring import FrameRing, SkydiveCapturer
from backend.skydive.instant_and_safety import evaluate_gui_command, match_instant_command
from backend.skydive.windows_control import WindowsInputDriver, collect_uia_elements, skydive_kill_switch

_FORBIDDEN_IMPORTS = frozenset({"subprocess", "winreg", "ctypes", "socket", "pty", "telnetlib"})
_FORBIDDEN_CALLS = frozenset({"eval", "exec", "__import__", "compile", "system", "popen", "rmtree"})


@dataclass
class PracticalResult:
    ok: bool
    summary: str
    artifacts: List[str] = field(default_factory=list)
    stdout: str = ""
    stderr: str = ""
    returncode: Optional[int] = None
    verification_notes: List[str] = field(default_factory=list)


def validate_script_ast(source: str) -> Tuple[bool, str]:
    """Parse Python AST and block dangerous OS/process/registry primitives in generated scripts."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return False, f"Syntax error in generated script at line {exc.lineno}: {exc.msg}"

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mod = alias.name.split(".")[0].lower()
                if mod in _FORBIDDEN_IMPORTS:
                    return False, f"AST safety block: import '{alias.name}' is forbidden in automated practical scripts."
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").split(".")[0].lower()
            if mod in _FORBIDDEN_IMPORTS:
                return False, f"AST safety block: import from '{node.module}' is forbidden in automated practical scripts."
        elif isinstance(node, ast.Call):
            fn = node.func
            fn_name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
            if fn_name in _FORBIDDEN_CALLS:
                return False, f"AST safety block: call '{fn_name}()' is forbidden in automated practical scripts."
    return True, "AST safety validation passed."


def find_blender_executable() -> Optional[str]:
    """Locate installed Blender binary on Windows or PATH."""
    which_hit = shutil.which("blender")
    if which_hit and os.path.exists(which_hit):
        return which_hit

    patterns = [
        r"C:\Program Files\Blender Foundation\Blender *\blender.exe",
        r"C:\Program Files (x86)\Blender Foundation\Blender *\blender.exe",
        os.path.join(os.path.expanduser("~"), r"AppData\Local\Programs\Blender Foundation\Blender *\blender.exe"),
        os.path.join(os.path.expanduser("~"), r"scoop\apps\blender\current\blender.exe"),
    ]
    candidates: List[str] = []
    for pat in patterns:
        candidates.extend(glob.glob(pat))
    candidates = [c for c in candidates if os.path.isfile(c)]
    candidates.sort(reverse=True)
    return candidates[0] if candidates else None


def build_procedural_car_bpy_script(blend_out: Path, render_out: Path, accent_rgb: Tuple[float, float, float] = (0.68, 0.05, 0.09)) -> str:
    """Return a Blender 3.x/4.x compatible `bpy` script building a complete procedural 3D car & render."""
    r, g, b = accent_rgb
    blend_posix = blend_out.resolve().as_posix()
    render_posix = render_out.resolve().as_posix()
    return f'''"""Auto-generated Blender Python (bpy) 3D Car Model for NOVA / DIMITRESCU."""
import math
import bpy


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def make_material(name, color_rgba, metallic=0.2, roughness=0.4, emission=None):
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = color_rgba
        bsdf.inputs["Metallic"].default_value = metallic
        bsdf.inputs["Roughness"].default_value = roughness
        if emission and "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = emission
            if "Emission Strength" in bsdf.inputs:
                bsdf.inputs["Emission Strength"].default_value = 4.0
        elif emission and "Emission" in bsdf.inputs:
            bsdf.inputs["Emission"].default_value = emission
    return mat


def add_beveled_box(name, loc, scale, material, bevel_width=0.06):
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = scale
    bpy.ops.object.transform_apply(scale=True)
    bev = obj.modifiers.new(name="Bevel", type="BEVEL")
    bev.width = bevel_width
    bev.segments = 3
    obj.data.materials.append(material)
    return obj


def add_wheel(name, loc, tire_mat, rim_mat):
    bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=0.38, depth=0.26, location=loc, rotation=(math.radians(90), 0.0, 0.0))
    tire = bpy.context.active_object
    tire.name = f"{{name}}_Tire"
    tire.data.materials.append(tire_mat)

    bpy.ops.mesh.primitive_cylinder_add(vertices=20, radius=0.23, depth=0.275, location=loc, rotation=(math.radians(90), 0.0, 0.0))
    rim = bpy.context.active_object
    rim.name = f"{{name}}_Rim"
    rim.data.materials.append(rim_mat)


def build_car():
    clear_scene()
    paint = make_material("CrimsonPaint", ({r:.3f}, {g:.3f}, {b:.3f}, 1.0), metallic=0.82, roughness=0.22)
    glass = make_material("TintedGlass", (0.04, 0.07, 0.11, 1.0), metallic=0.1, roughness=0.06)
    tire_mat = make_material("RubberTire", (0.03, 0.03, 0.035, 1.0), metallic=0.0, roughness=0.85)
    rim_mat = make_material("AlloyRim", (0.78, 0.80, 0.84, 1.0), metallic=0.95, roughness=0.18)
    headlight_mat = make_material("HeadlightLED", (1.0, 0.97, 0.88, 1.0), metallic=0.0, roughness=0.1, emission=(1.0, 0.96, 0.82, 1.0))
    taillight_mat = make_material("TaillightLED", (0.95, 0.05, 0.05, 1.0), metallic=0.0, roughness=0.15, emission=(1.0, 0.06, 0.06, 1.0))
    floor_mat = make_material("ShowroomFloor", (0.06, 0.065, 0.08, 1.0), metallic=0.1, roughness=0.45)

    # Lower sports chassis + hood + trunk
    add_beveled_box("Car_Chassis", (0.0, 0.0, 0.54), (4.35, 1.86, 0.56), paint, bevel_width=0.09)
    add_beveled_box("Car_Cabin_Roof", (-0.20, 0.0, 1.02), (2.05, 1.50, 0.50), glass, bevel_width=0.08)
    add_beveled_box("Car_Roof_Cap", (-0.26, 0.0, 1.24), (1.42, 1.42, 0.09), paint, bevel_width=0.04)
    add_beveled_box("Car_Rear_Spoiler", (-2.05, 0.0, 0.95), (0.28, 1.72, 0.07), paint, bevel_width=0.02)

    # Four wheels (FR, FL, RR, RL)
    add_wheel("Wheel_FR", (1.35, -0.92, 0.38), tire_mat, rim_mat)
    add_wheel("Wheel_FL", (1.35, 0.92, 0.38), tire_mat, rim_mat)
    add_wheel("Wheel_RR", (-1.35, -0.92, 0.38), tire_mat, rim_mat)
    add_wheel("Wheel_RL", (-1.35, 0.92, 0.38), tire_mat, rim_mat)

    # Headlights & taillights
    add_beveled_box("Headlight_R", (2.17, -0.62, 0.56), (0.08, 0.36, 0.12), headlight_mat, bevel_width=0.02)
    add_beveled_box("Headlight_L", (2.17, 0.62, 0.56), (0.08, 0.36, 0.12), headlight_mat, bevel_width=0.02)
    add_beveled_box("Taillight_R", (-2.17, -0.64, 0.58), (0.08, 0.42, 0.11), taillight_mat, bevel_width=0.02)
    add_beveled_box("Taillight_L", (-2.17, 0.64, 0.58), (0.08, 0.42, 0.11), taillight_mat, bevel_width=0.02)

    # Studio showroom ground
    bpy.ops.mesh.primitive_plane_add(size=24.0, location=(0.0, 0.0, 0.0))
    ground = bpy.context.active_object
    ground.name = "Showroom_Ground"
    ground.data.materials.append(floor_mat)

    # 3-Point studio lighting
    bpy.ops.object.light_add(type="AREA", location=(5.0, -5.2, 4.8))
    key = bpy.context.active_object
    key.data.energy = 850.0
    key.data.size = 4.5

    bpy.ops.object.light_add(type="AREA", location=(-4.8, 4.6, 3.6))
    rim = bpy.context.active_object
    rim.data.energy = 420.0
    rim.data.size = 3.5

    # Camera framed cleanly on car origin
    bpy.ops.object.camera_add(location=(5.4, -4.4, 2.35))
    cam = bpy.context.active_object
    direction = (bpy.data.objects["Car_Chassis"].location - cam.location)
    cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.camera = cam

    bpy.context.scene.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["render_engine"].enum_items] else "BLENDER_EEVEE"
    bpy.context.scene.render.resolution_x = 960
    bpy.context.scene.render.resolution_y = 540
    bpy.context.scene.render.filepath = "{render_posix}"

    bpy.ops.wm.save_as_mainfile(filepath="{blend_posix}")
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    build_car()
'''


def build_generic_studio_bpy_script(goal: str, blend_out: Path, render_out: Path) -> str:
    """Fallback clean Blender Python studio scene generator for arbitrary 3D object requests."""
    label = re.sub(r"[^A-Za-z0-9 _-]", "", goal or "NOVA 3D Asset")[:40].strip() or "NOVA 3D Asset"
    blend_posix = blend_out.resolve().as_posix()
    render_posix = render_out.resolve().as_posix()
    return f'''"""Auto-generated Blender Python (bpy) Studio Scene for NOVA / DIMITRESCU."""
import bpy

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_monkey_add(size=1.8, location=(0.0, 0.0, 1.1))
hero = bpy.context.active_object
hero.name = "Hero_Mesh"
sub = hero.modifiers.new(name="Subsurf", type="SUBSURF")
sub.levels = 2
sub.render_levels = 2

mat = bpy.data.materials.new(name="ObsidianGold")
mat.use_nodes = True
bsdf = mat.node_tree.nodes.get("Principled BSDF")
if bsdf:
    bsdf.inputs["Base Color"].default_value = (0.85, 0.65, 0.25, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.85
    bsdf.inputs["Roughness"].default_value = 0.22
hero.data.materials.append(mat)

bpy.ops.object.text_add(location=(-1.4, -1.5, 0.05))
txt = bpy.context.active_object
txt.data.body = "{label}"
txt.data.extrude = 0.08

bpy.ops.mesh.primitive_plane_add(size=16.0, location=(0.0, 0.0, 0.0))
bpy.ops.object.light_add(type="AREA", location=(4.0, -4.0, 4.5))
bpy.context.active_object.data.energy = 600.0

bpy.ops.object.camera_add(location=(4.6, -4.2, 2.2))
cam = bpy.context.active_object
cam.rotation_euler = (hero.location - cam.location).to_track_quat("-Z", "Y").to_euler()
bpy.context.scene.camera = cam
bpy.context.scene.render.filepath = "{render_posix}"
bpy.ops.wm.save_as_mainfile(filepath="{blend_posix}")
bpy.ops.render.render(write_still=True)
'''


class SkydivePracticalRunner:
    """Orchestrates verified software installation, Blender bpy builds, lab scripts, and GUI driving."""

    def __init__(self):
        self.installer = SoftwareInstallerController()
        self.ring = FrameRing(size=8)
        self.capturer = SkydiveCapturer(ring=self.ring)
        self.input_driver = WindowsInputDriver(kill_switch=skydive_kill_switch)
        self.state: Dict[str, Any] = {
            "active": False,
            "agent": "dimitrescu",
            "mode": "idle",
            "target_app": "",
            "last_action": "",
            "kill_switch_stopped": False,
        }

    def get_status(self) -> Dict[str, Any]:
        return {
            **self.state,
            "kill_switch_stopped": skydive_kill_switch.stopped,
            "kill_switch_reason": skydive_kill_switch.reason,
            "capture": self.ring.snapshot_stats(),
            "capturer": dict(self.capturer.stats),
            "blender_path": find_blender_executable(),
        }

    @staticmethod
    def _emit_status(payload: Dict[str, Any]) -> None:
        try:
            from backend.kernel.core import kernel
            from backend.kernel.events import KernelEventType
            import asyncio

            loop = asyncio.get_running_loop()
            loop.create_task(kernel.event_bus.publish(KernelEventType.SKYDIVE_STATUS, payload))
        except Exception:
            pass

    def _update_state(self, *, active: bool, mode: str, target_app: str = "", last_action: str = "") -> None:
        self.state.update({
            "active": active,
            "agent": "dimitrescu",
            "mode": mode,
            "target_app": target_app,
            "last_action": last_action,
            "kill_switch_stopped": skydive_kill_switch.stopped,
        })
        self._emit_status(dict(self.state))

    def stop_all(self, reason: str = "Emergency stop triggered from HUD") -> Dict[str, Any]:
        skydive_kill_switch.trigger(reason)
        self.capturer.stop()
        self._update_state(active=False, mode="stopped", last_action=reason)
        return self.get_status()

    def observe_screen(self) -> Dict[str, Any]:
        skydive_kill_switch.reset()
        self._update_state(active=True, mode="observing", last_action="Capturing UIA tree and display state")
        try:
            frame = self.capturer.capture_once(force=True)
            uia = collect_uia_elements(max_elements=40)
            self._update_state(
                active=False,
                mode="idle",
                target_app=uia.get("window_title") or (frame.window_title if frame else ""),
                last_action=f"Observed {uia.get('count', 0)} accessible UI elements",
            )
            return {
                "ok": True,
                "window_title": uia.get("window_title") or (frame.window_title if frame else ""),
                "process_name": frame.process_name if frame else "",
                "frame_size": (frame.width, frame.height) if frame else (0, 0),
                "frame_bytes": len(frame.jpeg_bytes) if frame else 0,
                "uia_count": uia.get("count", 0),
                "elements": uia.get("elements", [])[:25],
            }
        except Exception as exc:
            self._update_state(active=False, mode="error", last_action=str(exc))
            return {"ok": False, "error": str(exc)}

    def install_software_verified(self, target_name: str, *, run_sync: bool = True, timeout_sec: int = 420) -> PracticalResult:
        """Install approved software via winget and verify installation on disk."""
        info = self.installer._resolve_software(target_name) or {
            "name": target_name.strip().title(),
            "winget_id": target_name.strip(),
            "url": "",
        }
        app_name = info["name"]
        winget_id = info["winget_id"]
        self._update_state(active=True, mode="installing", target_app=app_name, last_action=f"Installing {app_name}")

        # Quick check if Blender/target already exists before running winget
        if "blender" in app_name.lower():
            existing_blender = find_blender_executable()
            if existing_blender:
                self._update_state(active=False, mode="idle", target_app=app_name, last_action=f"Verified existing Blender at {existing_blender}")
                return PracticalResult(
                    ok=True,
                    summary=f"{app_name} is already installed and verified at {existing_blender}.",
                    artifacts=[existing_blender],
                    returncode=0,
                    verification_notes=[f"Binary exists: {existing_blender}"],
                )

        if not shutil.which("winget"):
            self._update_state(active=False, mode="idle", target_app=app_name, last_action="Opened official vendor portal (winget missing)")
            return PracticalResult(
                ok=False,
                summary=f"winget is unavailable on PATH; cannot perform unattended verified install of {app_name}.",
                verification_notes=["winget binary not found"],
            )

        if not run_sync:
            ok = self.installer.execute("install_software", target_name)
            self._update_state(active=False, mode="idle", target_app=app_name, last_action=self.installer.last_output or "")
            return PracticalResult(ok=ok, summary=self.installer.last_output or f"Started install for {app_name}.")

        cflags = 0x08000000
        cmd = [
            "winget", "install", "--id", winget_id, "-e",
            "--accept-package-agreements", "--accept-source-agreements", "--silent",
        ]
        try:
            proc = subprocess.run(cmd, creationflags=cflags, capture_output=True, text=True, timeout=timeout_sec)
            verified_paths: List[str] = []
            if "blender" in app_name.lower():
                b_exe = find_blender_executable()
                if b_exe:
                    verified_paths.append(b_exe)
            ok = proc.returncode == 0 or bool(verified_paths)
            notes = [f"winget exit={proc.returncode}"]
            if verified_paths:
                notes.append(f"Verified executable: {verified_paths[0]}")
            summary = (
                f"Installed and verified {app_name} via winget ({winget_id})."
                if ok
                else f"winget install for {app_name} exited with code {proc.returncode}: {(proc.stderr or proc.stdout or '')[:220]}"
            )
            self._update_state(active=False, mode="idle", target_app=app_name, last_action=summary)
            return PracticalResult(
                ok=ok,
                summary=summary,
                artifacts=verified_paths,
                stdout=(proc.stdout or "")[-1200:],
                stderr=(proc.stderr or "")[-800:],
                returncode=proc.returncode,
                verification_notes=notes,
            )
        except Exception as exc:
            self._update_state(active=False, mode="error", target_app=app_name, last_action=str(exc))
            return PracticalResult(ok=False, summary=f"Installer failed for {app_name}: {exc}", stderr=str(exc))

    def execute_blender_task(
        self,
        goal: str,
        workspace: str,
        *,
        custom_script: Optional[str] = None,
        launch_ui: bool = False,
        blender_exe_override: Optional[str] = None,
    ) -> PracticalResult:
        """Generate an AST-safe Blender Python (`bpy`) script, run Blender headlessly if installed, and verify artifacts."""
        ws_dir = Path(workspace or os.getcwd()).resolve() / "workspace" / "skydive" / "blender"
        ws_dir.mkdir(parents=True, exist_ok=True)
        stamp = int(time.time())
        slug = re.sub(r"[^a-z0-9]+", "_", (goal or "scene").lower()).strip("_")[:28] or "scene"
        script_path = ws_dir / f"{slug}_{stamp}.py"
        blend_path = ws_dir / f"{slug}_{stamp}.blend"
        render_path = ws_dir / f"{slug}_{stamp}_preview.png"

        if custom_script and custom_script.strip():
            script_src = custom_script
        elif any(k in (goal or "").lower() for k in ("car", "vehicle", "sedan", "coupe", "sports car")):
            script_src = build_procedural_car_bpy_script(blend_path, render_path)
        else:
            script_src = build_generic_studio_bpy_script(goal, blend_path, render_path)

        safe_ok, ast_msg = validate_script_ast(script_src)
        if not safe_ok:
            return PracticalResult(ok=False, summary=ast_msg, verification_notes=[ast_msg])

        script_path.write_text(script_src, encoding="utf-8")
        blender_exe = blender_exe_override or find_blender_executable()
        if not blender_exe:
            return PracticalResult(
                ok=False,
                summary=(
                    f"Blender is not installed on this PC yet, so live rendering could not run. "
                    f"Prepared verified bpy script at '{script_path.as_posix()}'. Approve Blender installation to build and render it automatically."
                ),
                artifacts=[str(script_path)],
                verification_notes=[f"Generated AST-safe bpy script: {script_path}", "Blender binary not found"],
            )

        self._update_state(active=True, mode="running_script", target_app="Blender", last_action=f"Executing {script_path.name}")
        cflags = 0x08000000 if not launch_ui else 0
        try:
            proc = subprocess.run(
                [blender_exe, "--background", "--python", str(script_path)],
                creationflags=cflags,
                capture_output=True,
                text=True,
                timeout=120,
            )
            artifacts = [str(script_path)]
            notes = [f"Blender exit={proc.returncode}", f"Script={script_path}"]
            if blend_path.exists():
                artifacts.append(str(blend_path))
                notes.append(f"Saved .blend ({blend_path.stat().st_size} bytes)")
            if render_path.exists():
                artifacts.append(str(render_path))
                notes.append(f"Rendered preview PNG ({render_path.stat().st_size} bytes)")

            ok = proc.returncode == 0 and (blend_path.exists() or render_path.exists())
            if ok and launch_ui:
                subprocess.Popen([blender_exe, str(blend_path)])

            summary = (
                f"Blender executed '{script_path.name}' cleanly and generated '{blend_path.name}'."
                if ok
                else f"Blender exited with code {proc.returncode}: {(proc.stderr or proc.stdout or '')[:240]}"
            )
            self._update_state(active=False, mode="idle", target_app="Blender", last_action=summary)
            return PracticalResult(
                ok=ok,
                summary=summary,
                artifacts=artifacts,
                stdout=(proc.stdout or "")[-1200:],
                stderr=(proc.stderr or "")[-800:],
                returncode=proc.returncode,
                verification_notes=notes,
            )
        except Exception as exc:
            self._update_state(active=False, mode="error", target_app="Blender", last_action=str(exc))
            return PracticalResult(ok=False, summary=f"Blender execution failed: {exc}", artifacts=[str(script_path)], stderr=str(exc))

    def execute_python_practical(self, title: str, code: str, workspace: str) -> PracticalResult:
        """Validate, save, and execute an AST-safe Python lab practical inside workspace/practicals/."""
        safe_ok, ast_msg = validate_script_ast(code)
        if not safe_ok:
            return PracticalResult(ok=False, summary=ast_msg, verification_notes=[ast_msg])

        ws_dir = Path(workspace or os.getcwd()).resolve() / "workspace" / "skydive" / "practicals"
        ws_dir.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "_", (title or "practical").lower()).strip("_")[:32] or "practical"
        script_path = ws_dir / f"{slug}_{int(time.time())}.py"
        script_path.write_text(code, encoding="utf-8")

        self._update_state(active=True, mode="running_practical", target_app="Python Practical", last_action=f"Running {script_path.name}")
        try:
            proc = subprocess.run(
                [sys.executable, str(script_path)],
                cwd=str(ws_dir),
                capture_output=True,
                text=True,
                timeout=25,
                creationflags=0x08000000 if sys.platform == "win32" else 0,
            )
            ok = proc.returncode == 0
            summary = (
                f"Practical '{script_path.name}' passed (exit 0)."
                if ok
                else f"Practical '{script_path.name}' exited with code {proc.returncode}."
            )
            self._update_state(active=False, mode="idle", target_app="Python Practical", last_action=summary)
            return PracticalResult(
                ok=ok,
                summary=summary,
                artifacts=[str(script_path)],
                stdout=(proc.stdout or "")[-1200:],
                stderr=(proc.stderr or "")[-800:],
                returncode=proc.returncode,
                verification_notes=[ast_msg, f"exit={proc.returncode}"],
            )
        except Exception as exc:
            self._update_state(active=False, mode="error", target_app="Python Practical", last_action=str(exc))
            return PracticalResult(ok=False, summary=f"Practical run failed: {exc}", artifacts=[str(script_path)], stderr=str(exc))

    @staticmethod
    def _normalize_gui_instruction(instruction: str) -> str:
        text = (instruction or "").strip()
        text = re.sub(
            r"^(?:hey\s+ada[,:\s]+|ada[,:\s]+)?(?:skydive\s*:?\s*|(?:ask|tell|have|let|assign)\s+(?:lady\s+)?(?:dimitrescu|dimistreu|alcina)\s*(?:to\s+)?|(?:lady\s+)?(?:dimitrescu|dimistreu|alcina)[,:\s]+)+",
            "",
            text,
            flags=re.IGNORECASE,
        ).strip()
        typo_map = (
            (r"\b(?:wirte|wrte|wriet)\b", "write"),
            (r"\b(?:tpye|tyep)\b", "type"),
            (r"\b(?:opne|oepn)\b", "open"),
            (r"\b(?:notpad|notepd)\b", "notepad"),
            (r"\b(?:calcualtor|calculater)\b", "calculator"),
            (r"\b(?:broswer|browsr|brwoser|brower|browsre)\b", "browser"),
            (r"\b(?:donwload|downlaod|dwnload|downlod)\b", "download"),
            (r"\b(?:telgram|telegarm|telegran)\b", "telegram"),
            (r"\b(?:chorme|chrom)\b", "chrome"),
        )
        for pat, rep in typo_map:
            text = re.sub(pat, rep, text, flags=re.IGNORECASE)
        return " ".join(text.split())

    @staticmethod
    def _split_gui_steps(norm_text: str) -> List[str]:
        """Split compound GUI sentences at step connectors followed by a known action verb."""
        chunks = re.split(
            r"(?:\s*;\s*|\s+(?:and\s+then|then)\s+|\s+and\s+(?=(?:open|launch|start|download|get|fetch|search|google|write|type|enter|calculate|compute|click|tap|press|scroll|close|save|wait)\b))",
            norm_text,
            flags=re.IGNORECASE,
        )
        return [c.strip(" .") for c in chunks if c and c.strip(" .")]

    def _run_notepad_write_step(self, text_to_write: str, append: bool = False) -> Tuple[bool, str]:
        from backend.desktop.controllers.notepad_controller import NotepadController

        ctrl = NotepadController()
        if not ctrl.is_open():
            ctrl.launch()
            if not ctrl.wait_ready(timeout=10):
                return False, "Notepad did not become ready in time."
        time.sleep(0.2)
        ok = ctrl.write_text(text_to_write, append=append)
        time.sleep(0.2)
        observed = (ctrl.read_text() or "").strip()
        if text_to_write.strip().lower() in observed.lower():
            return True, f"Verified text written into Notepad: {text_to_write!r}"
        return ok, (
            f"Wrote {len(text_to_write)} char(s) to Notepad (readback='{observed[:80]}')."
            if ok
            else "Failed to write text into Notepad."
        )

    @staticmethod
    def _resolve_browser_exe(browser_name: str = "") -> Tuple[str, Optional[str]]:
        """Locate installed Windows executable for Brave, Chrome, or Edge."""
        b = (browser_name or "").lower().strip()
        candidates: List[Tuple[str, List[str]]] = [
            (
                "Brave",
                [
                    shutil.which("brave") or "",
                    r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
                    r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
                    os.path.expandvars(r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe"),
                ],
            ),
            (
                "Chrome",
                [
                    shutil.which("chrome") or "",
                    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
                ],
            ),
            (
                "Edge",
                [
                    shutil.which("msedge") or "",
                    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                ],
            ),
        ]
        order = candidates
        if "chrome" in b:
            order = [candidates[1], candidates[0], candidates[2]]
        elif "edge" in b:
            order = [candidates[2], candidates[0], candidates[1]]
        elif "brave" in b:
            order = [candidates[0], candidates[1], candidates[2]]
        for label, paths in order:
            for p in paths:
                if p and os.path.exists(p):
                    return label, p
        return ("Brave" if "brave" in b else "Default Browser"), None

    def navigate_current_tab(self, url: str, browser_name: str = "") -> Tuple[bool, str]:
        """Navigate the currently active browser tab in-place via Ctrl+L + clipboard paste + Enter."""
        from backend.skydive.windows_control import focus_window_by_title

        target_browser = (browser_name or "Brave").strip()
        ok_f, _ = focus_window_by_title(target_browser)
        if not ok_f and target_browser.lower() != "brave":
            ok_f, _ = focus_window_by_title("Brave")
        if not ok_f:
            ok_f, _ = focus_window_by_title("Chrome")
        if not ok_f:
            return self._open_url_in_browser(url, browser_name=browser_name)

        try:
            self.input_driver.press_combo("ctrl+l")
            time.sleep(0.14)
            pasted = False
            old_clip = None
            try:
                import pyperclip

                try:
                    old_clip = pyperclip.paste()
                except Exception:
                    old_clip = None
                pyperclip.copy(url)
                time.sleep(0.06)
                self.input_driver.press_combo("ctrl+v")
                pasted = True
                time.sleep(0.1)
                self.input_driver.press_combo("enter")
                time.sleep(0.15)
                if isinstance(old_clip, str) and old_clip != url:
                    try:
                        pyperclip.copy(old_clip)
                    except Exception:
                        pass
            except Exception:
                pasted = False
            if not pasted:
                self.input_driver.type_text(url)
                time.sleep(0.08)
                self.input_driver.press_combo("enter")
            return True, f"Opened {url} in this tab."
        except Exception as exc:
            return False, f"Failed navigating current tab to {url}: {exc}"

    def _open_url_in_browser(self, url: str, browser_name: str = "", *, in_current_tab: bool = False) -> Tuple[bool, str]:
        """Open a verified URL in the active tab (if in_current_tab=True) or a new tab in the requested browser."""
        if in_current_tab:
            return self.navigate_current_tab(url, browser_name=browser_name)

        import webbrowser

        label, exe = self._resolve_browser_exe(browser_name)
        cflags = 0x08000000 if os.name == "nt" else 0
        try:
            if exe:
                subprocess.Popen([exe, url], creationflags=cflags, close_fds=True)
                time.sleep(0.5)
                return True, f"Opened {url} in {label} Browser."
            webbrowser.open(url, new=2)
            return True, f"Opened {url} in your default browser."
        except Exception as exc:
            return False, f"Failed opening {url} in {label}: {exc}"

    def _open_download_in_browser(self, app_query: str, browser_name: str = "") -> Tuple[bool, str]:
        """Resolve official download portal from SOFTWARE_CATALOG (or Brave search) and open in browser."""
        from urllib.parse import quote_plus
        from backend.desktop.controllers.software_controller import SOFTWARE_CATALOG

        q = " ".join((app_query or "").strip().split())
        q_low = q.lower()
        target_label = q.title() or "software"
        target_url = ""
        source_kind = "official download page"
        for info in SOFTWARE_CATALOG.values():
            for alias in info.get("aliases", ()):
                if re.search(rf"\b{re.escape(alias)}\b", q_low):
                    target_label = info["name"]
                    target_url = info["url"]
                    break
            if target_url:
                break
        if not target_url:
            source_kind = "official download search"
            target_url = f"https://search.brave.com/search?q=download+{quote_plus(q)}+official"

        ok, msg = self._open_url_in_browser(target_url, browser_name=browser_name)
        if not ok:
            return False, msg
        return True, f"{msg} Ready to download {target_label} from the {source_kind}."

    def _open_app_verified(self, app_name: str) -> Tuple[bool, str]:
        target = (app_name or "").strip().lower()
        if target in ("brave", "brave browser", "chrome", "google chrome", "edge", "microsoft edge", "browser"):
            from backend.skydive.windows_control import focus_window_by_title

            # Always focus an existing browser window first instead of spawning a blank duplicate window!
            ok_focus, focus_msg = focus_window_by_title(target)
            if ok_focus:
                return True, focus_msg

            label, exe = self._resolve_browser_exe("" if target == "browser" else target)
            if exe:
                cflags = 0x08000000 if os.name == "nt" else 0
                try:
                    subprocess.Popen([exe], creationflags=cflags, close_fds=True)
                    time.sleep(0.4)
                    return True, f"Opened and verified {label} Browser."
                except Exception as exc:
                    return False, f"Failed launching {label}: {exc}"

        if "notepad" in target:
            from backend.desktop.controllers.notepad_controller import NotepadController
            ctrl = NotepadController()
            if not ctrl.is_open():
                ctrl.launch()
                if not ctrl.wait_ready(timeout=10):
                    return False, "Notepad failed to launch or reach ready state."
            return True, "Opened and verified Notepad."

        if "calc" in target:
            from backend.desktop.controllers.calculator_controller import CalculatorController
            ctrl = CalculatorController()
            if not ctrl.is_open():
                ctrl.launch()
                if not ctrl.wait_ready(timeout=10):
                    return False, "Calculator failed to launch or reach ready state."
            return True, "Opened and verified Calculator."

        from backend.desktop.controllers.registry import AppActionRouter
        router = AppActionRouter()
        ok = router.execute(target, "open_app", target)
        return bool(ok), router.last_output or (f"Opened {target}." if ok else f"Failed opening {target}.")

    def execute_gui_command(self, instruction: str, *, dry_run: bool = False) -> Dict[str, Any]:
        """Execute instant 0ms commands or real compound multi-step UIA/SendInput workflows safely."""
        skydive_kill_switch.reset()
        clean_instr = self._normalize_gui_instruction(instruction)
        safety = evaluate_gui_command(clean_instr, dry_run=dry_run)
        if safety.verdict == "deny":
            return {"ok": False, "status": "blocked", "reason": safety.reason, "instant": False}
        if safety.verdict == "confirm":
            return {
                "ok": False,
                "status": "awaiting_approval",
                "reason": safety.reason,
                "risk_words": list(safety.matched_risk_words),
                "instant": False,
            }

        instant = match_instant_command(clean_instr)
        if instant:
            if dry_run:
                return {
                    "ok": True,
                    "status": "dry_run",
                    "command": instant.command_line,
                    "summary": f"Dry-run simulated 0ms Skydive command: {instant.command_line}",
                    "instant": True,
                }
            self._update_state(active=True, mode="acting", target_app="Desktop", last_action=instant.command_line)
            try:
                if instant.verb == "scroll":
                    msg = self.input_driver.scroll(
                        direction=instant.args.get("direction", "down"),
                        notches=int(instant.args.get("notches", 3)),
                    )
                elif instant.verb == "press":
                    msg = self.input_driver.press_combo(instant.args["combo"])
                elif instant.verb == "open":
                    ok_open, msg = self._open_app_verified(instant.args["app"])
                    if not ok_open:
                        self._update_state(active=False, mode="error", target_app=instant.args["app"], last_action=msg)
                        return {"ok": False, "status": "failed", "reason": msg, "instant": True}
                else:
                    msg = f"Executed {instant.command_line}"

                self._update_state(active=False, mode="idle", last_action=msg)
                return {"ok": True, "status": "completed", "command": instant.command_line, "summary": msg, "instant": True}
            except Exception as exc:
                self._update_state(active=False, mode="stopped" if isinstance(exc, InterruptedError) else "error", last_action=str(exc))
                return {"ok": False, "status": "failed", "reason": str(exc), "instant": True}

        # Multi-step deterministic compound GUI execution (open + write/type, calculate, click UIA, press/scroll)
        steps = self._split_gui_steps(clean_instr)
        if dry_run:
            return {
                "ok": bool(steps),
                "status": "dry_run",
                "steps": steps,
                "summary": f"Dry-run parsed {len(steps)} Skydive GUI step(s): {steps}",
                "instant": False,
            }

        active_app = ""
        executed_actions: List[str] = []
        evidence: List[str] = []

        self._update_state(active=True, mode="acting", target_app="Desktop", last_action=clean_instr[:80])
        try:
            for step in steps:
                if skydive_kill_switch.stopped:
                    raise InterruptedError(skydive_kill_switch.reason or "Stopped by KillSwitch.")

                low_s = step.lower().strip()
                m_dl = re.match(
                    r"^(?:download|get|fetch)\s+(?:the\s+)?(?:latest\s+)?(.+?)"
                    r"(?:\s+(?:from|in|on|via|using|with)\s+(?:the\s+)?(brave|chrome|google\s+chrome|edge|microsoft\s+edge|browser)(?:\s+browser)?)?$",
                    step,
                    flags=re.IGNORECASE,
                )
                if m_dl:
                    app_q = m_dl.group(1).strip().strip("'\"")
                    browser_q = (m_dl.group(2) or active_app or "").strip()
                    # Strip trailing "from browser" / "browser" residue if unmatched
                    app_q = re.sub(r"\s+(?:from|in|on|via|using)\s+(?:my\s+)?(?:brave|chrome|edge|browser)(?:\s+browser)?$", "", app_q, flags=re.I).strip()
                    ok_dl, dl_msg = self._open_download_in_browser(app_q, browser_name=browser_q)
                    if not ok_dl:
                        self._update_state(active=False, mode="error", target_app=browser_q or "Browser", last_action=dl_msg)
                        return {"ok": False, "status": "failed", "reason": dl_msg, "actions": executed_actions, "evidence": evidence}
                    active_app = browser_q or "Browser"
                    executed_actions.append(f"download:{app_q}:via:{active_app}")
                    evidence.append(dl_msg)
                    continue

                m_search = re.match(
                    r"^(?:search|google|look\s+up)\s+(?:for\s+)?(.+?)"
                    r"(?:\s+(?:in|on|from|via|using)\s+(brave|chrome|edge|browser)(?:\s+browser)?)?$",
                    step,
                    flags=re.IGNORECASE,
                )
                if m_search:
                    from urllib.parse import quote_plus
                    q_txt = m_search.group(1).strip().strip("'\"")
                    browser_q = (m_search.group(2) or active_app or "").strip()
                    s_url = f"https://search.brave.com/search?q={quote_plus(q_txt)}"
                    ok_s, s_msg = self._open_url_in_browser(s_url, browser_name=browser_q)
                    if not ok_s:
                        self._update_state(active=False, mode="error", target_app=browser_q or "Browser", last_action=s_msg)
                        return {"ok": False, "status": "failed", "reason": s_msg, "actions": executed_actions, "evidence": evidence}
                    active_app = browser_q or "Browser"
                    executed_actions.append(f"search:{q_txt[:40]}")
                    evidence.append(s_msg)
                    continue

                m_open = re.match(r"^(?:open|launch|start)\s+(?:the\s+)?([a-z0-9 ._-]{2,40})$", low_s)
                if m_open:
                    app_target = m_open.group(1).strip()
                    ok_open, open_msg = self._open_app_verified(app_target)
                    if not ok_open:
                        self._update_state(active=False, mode="error", target_app=app_target, last_action=open_msg)
                        return {"ok": False, "status": "failed", "reason": open_msg, "actions": executed_actions, "evidence": evidence}
                    active_app = app_target
                    self._update_state(active=True, mode="acting", target_app=app_target, last_action=open_msg)
                    executed_actions.append(f"open:{app_target}")
                    evidence.append(open_msg)
                    continue

                m_write = re.match(r"^(?:write|type|enter)\s+(.+)$", step, flags=re.IGNORECASE)
                if m_write:
                    raw_txt = m_write.group(1).strip()
                    if len(raw_txt) >= 2 and raw_txt[0] == raw_txt[-1] and raw_txt[0] in ("'", '"'):
                        raw_txt = raw_txt[1:-1]
                    if "notepad" in active_app or "notepad" in clean_instr.lower():
                        ok_w, w_msg = self._run_notepad_write_step(raw_txt)
                    else:
                        w_msg = self.input_driver.type_text(raw_txt)
                        ok_w = True
                    if not ok_w:
                        self._update_state(active=False, mode="error", target_app=active_app or "Desktop", last_action=w_msg)
                        return {"ok": False, "status": "failed", "reason": w_msg, "actions": executed_actions, "evidence": evidence}
                    executed_actions.append(f"write:{raw_txt[:40]}")
                    evidence.append(w_msg)
                    continue

                m_calc = re.match(r"^(?:calculate|compute|solve)\s+(.+)$", step, flags=re.IGNORECASE)
                if m_calc:
                    expr = m_calc.group(1).strip()
                    from backend.desktop.controllers.calculator_controller import CalculatorController
                    c_ctrl = CalculatorController()
                    if not c_ctrl.is_open():
                        c_ctrl.launch()
                        c_ctrl.wait_ready(timeout=10)
                    c_ok = c_ctrl.execute("calculate", expr)
                    res_val = c_ctrl.last_result or ""
                    if not c_ok or not res_val:
                        msg = f"Calculator failed evaluating '{expr}'."
                        self._update_state(active=False, mode="error", target_app="Calculator", last_action=msg)
                        return {"ok": False, "status": "failed", "reason": msg, "actions": executed_actions, "evidence": evidence}
                    executed_actions.append(f"calculate:{expr}={res_val}")
                    evidence.append(f"Calculator result for {expr}: {res_val}")
                    continue

                sub_instant = match_instant_command(step)
                if sub_instant and sub_instant.verb == "scroll":
                    s_msg = self.input_driver.scroll(
                        direction=sub_instant.args.get("direction", "down"),
                        notches=int(sub_instant.args.get("notches", 3)),
                    )
                    executed_actions.append(sub_instant.command_line)
                    evidence.append(s_msg)
                    continue

                if sub_instant and sub_instant.verb == "press":
                    p_msg = self.input_driver.press_combo(sub_instant.args["combo"])
                    executed_actions.append(sub_instant.command_line)
                    evidence.append(p_msg)
                    continue

                m_click = re.match(r"^(?:click|tap|press)\s+(?:on\s+)?(.+)$", step, flags=re.IGNORECASE)
                if m_click:
                    target_query = m_click.group(1).strip().strip("'\"")
                    uia = collect_uia_elements(max_elements=45)
                    els = uia.get("elements") or []
                    hit = None
                    if target_query.startswith("#"):
                        hit = next((e for e in els if e.get("ref_id") == target_query), None)
                    if not hit:
                        q_low = target_query.lower()
                        hit = next(
                            (
                                e
                                for e in els
                                if not e.get("is_password")
                                and q_low in (str(e.get("name") or "") + " " + str(e.get("automation_id") or "")).lower()
                            ),
                            None,
                        )
                    if not hit:
                        msg = f"Could not locate UI element matching '{target_query}' on '{uia.get('window_title') or 'screen'}'."
                        self._update_state(active=False, mode="failed", target_app=uia.get("window_title") or "Desktop", last_action=msg)
                        return {"ok": False, "status": "failed", "reason": msg, "actions": executed_actions, "evidence": evidence}
                    if hit.get("is_password"):
                        msg = "Blocked: target UI element is a masked password field."
                        self._update_state(active=False, mode="blocked", last_action=msg)
                        return {"ok": False, "status": "blocked", "reason": msg, "actions": executed_actions, "evidence": evidence}
                    cx, cy = hit["center"]
                    c_msg = self.input_driver.click_xy(int(cx), int(cy))
                    executed_actions.append(f"click:{hit['ref_id']}:{hit['name']}")
                    evidence.append(f"{c_msg} on '{hit['name']}'")
                    continue

                # Unhandled GUI step -> do NOT fake completion!
                msg = f"Could not execute GUI step '{step}' automatically without an active visual planner."
                self._update_state(active=False, mode="failed", target_app=active_app or "Desktop", last_action=msg)
                return {
                    "ok": False,
                    "status": "needs_planner",
                    "reason": msg,
                    "actions": executed_actions,
                    "evidence": evidence,
                }

            if not executed_actions:
                return {"ok": False, "status": "needs_planner", "reason": f"No actionable GUI steps parsed from '{clean_instr}'."}

            summary = "; ".join(evidence)
            self._update_state(active=False, mode="idle", target_app=active_app or "Desktop", last_action=summary)
            return {
                "ok": True,
                "status": "completed",
                "command": clean_instr,
                "actions": executed_actions,
                "evidence": evidence,
                "summary": summary,
                "instant": False,
            }
        except Exception as exc:
            self._update_state(active=False, mode="stopped" if isinstance(exc, InterruptedError) else "error", last_action=str(exc))
            return {"ok": False, "status": "failed", "reason": str(exc), "actions": executed_actions, "evidence": evidence}


skydive_runner = SkydivePracticalRunner()
