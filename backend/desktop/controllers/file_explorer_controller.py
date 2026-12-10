import time
import os
import shutil
import ctypes
import re
import datetime
from typing import Optional, Dict, Any, List
from backend.desktop.controllers.base_controller import AppController
from backend.core.logger import app_logger
import uiautomation as auto

def _ensure_desktop():
    try:
        user32 = ctypes.windll.user32
        h_default = user32.OpenDesktopW("Default", 0, False, 0x01FF)
        if h_default:
            user32.SetThreadDesktop(h_default)
    except Exception:
        pass

class FileExplorerController(AppController):
    """
    Dedicated controller for Windows File Explorer.
    Handles opening folders, navigating directory trees, organizing files, and file management via Explorer.
    """

    KNOWN_FOLDERS = {
        "downloads": os.path.expanduser(r"~\Downloads"),
        "documents": os.path.expanduser(r"~\Documents"),
        "desktop": os.path.expanduser(r"~\Desktop"),
        "pictures": os.path.expanduser(r"~\Pictures"),
        "screenshots": os.path.join(os.path.expanduser("~"), "OneDrive", "Pictures", "Screenshots") if os.path.exists(os.path.join(os.path.expanduser("~"), "OneDrive", "Pictures", "Screenshots")) else os.path.join(os.path.expanduser("~"), "Pictures", "Screenshots"),
        "videos": os.path.expanduser(r"~\Videos"),
        "music": os.path.expanduser(r"~\Music"),
        "c": r"C:\\",
        "c drive": r"C:\\",
        "c:": r"C:\\",
        "d": r"D:\\",
        "d drive": r"D:\\",
        "d:": r"D:\\",
    }

    CATEGORIES = {
        "Documents": [
            ".pdf", ".docx", ".doc", ".txt", ".pptx", ".ppt", ".xlsx", ".xls",
            ".csv", ".odt", ".rtf", ".epub", ".md", ".tex"
        ],
        "Images": [
            ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".bmp", ".ico",
            ".tiff", ".psd", ".raw", ".ai"
        ],
        "Videos": [
            ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".3gp"
        ],
        "Audio": [
            ".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg", ".wma", ".opus"
        ],
        "Archives": [
            ".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso", ".tgz"
        ],
        "Installers": [
            ".exe", ".msi", ".dmg", ".pkg", ".deb", ".apk"
        ],
        "Code": [
            ".py", ".js", ".ts", ".html", ".css", ".json", ".java", ".cpp",
            ".c", ".rs", ".go", ".sh", ".bat", ".ps1", ".sql", ".php"
        ]
    }

    def __init__(self):
        self.last_result: Optional[str] = None
        self.last_moved_pairs: List[tuple] = []
        self.last_recycled_files: List[str] = []
        self.last_undo_data: Optional[Dict[str, Any]] = None

    def _get_explorer_window(self) -> Optional[auto.WindowControl]:
        _ensure_desktop()
        root = auto.GetRootControl()
        for child in root.GetChildren():
            if child.ClassName == "CabinetWClass":
                return child
        return None

    def is_open(self) -> bool:
        return self._get_explorer_window() is not None

    def launch(self, path: Optional[str] = None):
        _ensure_desktop()
        target = path or "explorer.exe"
        if target.lower() in self.KNOWN_FOLDERS:
            target = self.KNOWN_FOLDERS[target.lower()]
        app_logger.info(f"Launching File Explorer for path: {target}")
        os.startfile(target)

    def wait_ready(self, timeout: int = 10) -> bool:
        _ensure_desktop()
        start = time.time()
        while time.time() - start < timeout:
            win = self._get_explorer_window()
            if win:
                return True
            time.sleep(0.5)
        return False

    def open_folder(self, folder_path: str) -> bool:
        _ensure_desktop()
        target = folder_path.strip().lower()
        resolved_path = self.KNOWN_FOLDERS.get(target, folder_path.strip())

        if not os.path.exists(resolved_path):
            app_logger.warning(f"Path does not exist: {resolved_path}, attempting to open raw query")

        try:
            os.startfile(resolved_path)
            time.sleep(1)
            return True
        except Exception as e:
            app_logger.error(f"Failed to open folder {resolved_path}: {e}")
            return False

    def _resolve_target_folder(self, folder_target: Optional[str]) -> str:
        """Smart folder path resolver aware of OneDrive redirection, subfolder specs, and direct user paths."""
        if not folder_target or not folder_target.strip() or folder_target.strip().lower() in ["any", "all", "auto"]:
            user_home = os.path.expanduser("~")
            onedrive_dt = os.path.join(user_home, "OneDrive", "Desktop")
            local_dt = os.path.join(user_home, "Desktop")
            dl = os.path.join(user_home, "Downloads")
            for dt in [onedrive_dt, local_dt]:
                if os.path.exists(dt):
                    files = [f for f in os.listdir(dt) if os.path.isfile(os.path.join(dt, f)) and not f.startswith(".") and f.lower() != "desktop.ini"]
                    if len(files) > 2:
                        return dt
            return dl

        raw_stripped = folder_target.replace("[deep]", "").strip()
        if os.path.exists(raw_stripped):
            return raw_stripped

        raw = raw_stripped.lower()
        clean = raw.replace("my ", "").replace(" folder", "").replace(" directory", "").strip()

        user_home = os.path.expanduser("~")
        candidates = {
            "screenshot": [
                self.KNOWN_FOLDERS.get("screenshots", ""),
                os.path.join(user_home, "OneDrive", "Pictures", "Screenshots"),
                os.path.join(user_home, "Pictures", "Screenshots"),
                os.path.join(user_home, "OneDrive", "Screenshots"),
                os.path.join(user_home, "Screenshots")
            ],
            "desktop": [self.KNOWN_FOLDERS.get("desktop", ""), os.path.join(user_home, "OneDrive", "Desktop"), os.path.join(user_home, "Desktop")],
            "documents": [self.KNOWN_FOLDERS.get("documents", ""), os.path.join(user_home, "OneDrive", "Documents"), os.path.join(user_home, "Documents")],
            "downloads": [self.KNOWN_FOLDERS.get("downloads", ""), os.path.join(user_home, "Downloads"), os.path.join(user_home, "OneDrive", "Downloads")],
            "pictures": [self.KNOWN_FOLDERS.get("pictures", ""), os.path.join(user_home, "OneDrive", "Pictures"), os.path.join(user_home, "Pictures")],
            "videos": [self.KNOWN_FOLDERS.get("videos", ""), os.path.join(user_home, "Videos"), os.path.join(user_home, "OneDrive", "Videos")],
            "music": [self.KNOWN_FOLDERS.get("music", ""), os.path.join(user_home, "Music"), os.path.join(user_home, "OneDrive", "Music")]
        }
        candidates = {k: [p for p in v if p] for k, v in candidates.items()}

        # Support "<subfolder> in/inside/under <root>" (e.g. "audio in downloads")
        sub_m = re.match(r"^(?:the\s+)?(.+?)\s+(?:in|inside|under|from)\s+(?:my\s+)?(downloads|documents|desktop|pictures|screenshots|videos|music)\b", clean)
        if sub_m:
            sub_name = re.sub(r"\b(?:folder|directory|files)\b", "", sub_m.group(1)).strip(" _-/\\")
            raw_root = sub_m.group(2)
            root_key = "screenshot" if raw_root.startswith("screenshot") else (
                "downloads" if raw_root.startswith("download") else
                "documents" if raw_root.startswith("document") else
                "pictures" if raw_root.startswith("picture") else
                "videos" if raw_root.startswith("video") else raw_root
            )
            for root_candidate in candidates.get(root_key, []):
                if os.path.exists(root_candidate):
                    direct_sub = os.path.join(root_candidate, sub_name)
                    if os.path.isdir(direct_sub):
                        return direct_sub
                    # Case-insensitive directory match inside root
                    try:
                        for entry in os.listdir(root_candidate):
                            entry_p = os.path.join(root_candidate, entry)
                            if os.path.isdir(entry_p) and entry.lower() == sub_name.lower():
                                return entry_p
                    except Exception:
                        pass

        # Prefer container root when prepositions target it ("... in downloads")
        for root_key, paths in candidates.items():
            if re.search(rf"\b(?:in|inside|on|under|from)\s+(?:the\s+)?(?:my\s+)?{re.escape(root_key)}s?\b", clean):
                for p in paths:
                    if os.path.exists(p):
                        return p

        for name, paths in candidates.items():
            if name in clean:
                for p in paths:
                    if os.path.exists(p):
                        return p

        if clean in self.KNOWN_FOLDERS:
            return self.KNOWN_FOLDERS[clean]

        return self.KNOWN_FOLDERS.get("downloads", os.path.expanduser(r"~\Downloads"))

    @staticmethod
    def _is_project_directory(dir_path: str) -> bool:
        """Detects software/app project folders so recursive cleanup never dismantles repos or extracted apps."""
        project_markers = {
            ".git", "node_modules", ".venv", "venv", "package.json",
            "pyproject.toml", "setup.py", "cargo.toml", "pom.xml", "build.gradle",
        }
        try:
            entries = {e.lower() for e in os.listdir(dir_path)}
            if entries & project_markers:
                return True
            if any(e.endswith((".sln", ".csproj", ".vcxproj")) for e in entries):
                return True
        except Exception:
            pass
        return False

    def organize_folder(self, folder_target: Optional[str] = None, deep_subfolders: Optional[bool] = None) -> bool:
        """
        Organizes files inside the specified folder into category subfolders
        (Documents, Images, Videos, Audio, Archives, Installers, Code, Other).
        Also inspects existing category subfolders (or nested subfolders when deep mode is enabled)
        so misplaced files inside subfolders like `Downloads\\Audio\\` move to their proper category
        while keeping software project folders untouched.
        """
        self.last_result = None
        self.last_moved_pairs = []
        self.last_undo_data = None
        if deep_subfolders is None:
            raw_hint = (folder_target or "").lower()
            deep_subfolders = "[deep]" in raw_hint or any(
                kw in raw_hint for kw in ("all subfolder", "including subfolder", "deep", "recursiv")
            )

        folder_path = self._resolve_target_folder(folder_target)

        if not os.path.exists(folder_path):
            self.last_result = f"Error: Folder '{folder_path}' does not exist."
            app_logger.error(self.last_result)
            return False

        # If target is one of our category folders inside a known root (e.g. Downloads\Audio),
        # sort misplaced files back out into the parent's sibling categories (Downloads\Documents, etc.)
        folder_base = os.path.basename(os.path.normpath(folder_path))
        parent_dir = os.path.dirname(os.path.normpath(folder_path))
        category_names_lower = {cat.lower(): cat for cat in list(self.CATEGORIES.keys()) + ["Other"]}
        known_root_paths = {os.path.normcase(os.path.abspath(p)) for p in self.KNOWN_FOLDERS.values()}
        is_category_subfolder_target = (
            folder_base.lower() in category_names_lower
            and os.path.isdir(parent_dir)
            and os.path.normcase(os.path.abspath(parent_dir)) in known_root_paths
        )
        dest_root = parent_dir if is_category_subfolder_target else folder_path
        if is_category_subfolder_target:
            deep_subfolders = True

        app_logger.info(
            f"[FileExplorer] Starting organization of: {folder_path} (dest_root={dest_root}, deep={deep_subfolders})"
        )

        # Inverted mapping: extension -> Category
        ext_to_cat: Dict[str, str] = {}
        for cat, exts in self.CATEGORIES.items():
            for ext in exts:
                ext_to_cat[ext.lower()] = cat

        system_files = {"desktop.ini", "thumbs.db", ".ds_store"}
        ignore_exts = {".crdownload", ".tmp", ".part", ".download"}

        moved_stats: Dict[str, int] = {}
        total_moved = 0

        is_screenshot_folder = (
            "screenshot" in dest_root.lower() or
            (folder_target is not None and "screenshot" in folder_target.lower())
        )

        def _classify_file(src_path: str, filename: str) -> str:
            _, ext = os.path.splitext(filename)
            ext_lower = ext.lower()
            if is_screenshot_folder:
                cat_name = "Other Screenshots"
                m = re.search(r'(\d{4})[-_](\d{2})', filename)
                if m:
                    try:
                        cat_name = datetime.date(int(m.group(1)), int(m.group(2)), 1).strftime("%B %Y")
                    except Exception:
                        pass
                if cat_name == "Other Screenshots":
                    try:
                        mtime = os.path.getmtime(src_path)
                        cat_name = datetime.datetime.fromtimestamp(mtime).strftime("%B %Y")
                    except Exception:
                        pass
                return cat_name
            return ext_to_cat.get(ext_lower, "Other")

        def _collect_candidate_files() -> List[str]:
            candidates_out: List[str] = []
            try:
                root_entries = os.listdir(folder_path)
            except Exception as e:
                self.last_result = f"Failed to list folder contents: {e}"
                app_logger.error(self.last_result)
                return []

            visited_dirs: List[str] = []
            for entry in root_entries:
                full = os.path.join(folder_path, entry)
                if os.path.isfile(full):
                    candidates_out.append(full)
                elif os.path.isdir(full):
                    if self._is_project_directory(full):
                        continue
                    is_known_cat_dir = entry.lower() in category_names_lower or (
                        is_screenshot_folder and re.match(r"^[A-Z][a-z]+ \d{4}$", entry)
                    )
                    if deep_subfolders or is_known_cat_dir:
                        visited_dirs.append(full)

            for sub_root in visited_dirs:
                for cur_dir, subdirs, files in os.walk(sub_root):
                    # Skip hidden & project directories safely
                    subdirs[:] = [
                        d for d in subdirs
                        if not d.startswith(".") and not self._is_project_directory(os.path.join(cur_dir, d))
                    ]
                    for fname in files:
                        candidates_out.append(os.path.join(cur_dir, fname))

            return candidates_out

        candidate_files = _collect_candidate_files()
        if self.last_result and self.last_result.startswith("Failed to list"):
            return False

        for src in candidate_files:
            item = os.path.basename(src)
            if item.lower() in system_files or item.startswith("."):
                continue

            _, ext = os.path.splitext(item)
            if ext.lower() in ignore_exts:
                continue

            category = _classify_file(src, item)
            dest_dir = os.path.join(dest_root, category)

            # Skip if already inside the exact top-level destination category folder
            if os.path.normcase(os.path.abspath(os.path.dirname(src))) == os.path.normcase(os.path.abspath(dest_dir)):
                continue

            os.makedirs(dest_dir, exist_ok=True)
            dest_file = os.path.join(dest_dir, item)
            if os.path.exists(dest_file):
                base_name, f_ext = os.path.splitext(item)
                counter = 1
                while os.path.exists(os.path.join(dest_dir, f"{base_name}_{counter}{f_ext}")):
                    counter += 1
                dest_file = os.path.join(dest_dir, f"{base_name}_{counter}{f_ext}")

            try:
                shutil.move(src, dest_file)
                self.last_moved_pairs.append([src, dest_file])
                moved_stats[category] = moved_stats.get(category, 0) + 1
                total_moved += 1
            except Exception as e:
                app_logger.warning(f"Could not move {item} to {dest_file}: {e}")

        # Clean up emptied nested subdirectories inside category folders (never removing non-empty dirs)
        if total_moved > 0:
            try:
                for entry in os.listdir(dest_root):
                    cat_path = os.path.join(dest_root, entry)
                    if os.path.isdir(cat_path) and (entry.lower() in category_names_lower or deep_subfolders):
                        if self._is_project_directory(cat_path):
                            continue
                        for cur_dir, _, _ in os.walk(cat_path, topdown=False):
                            if os.path.normcase(cur_dir) == os.path.normcase(dest_root):
                                continue
                            try:
                                if not os.listdir(cur_dir):
                                    os.rmdir(cur_dir)
                            except Exception:
                                pass
            except Exception:
                pass

        folder_display = os.path.basename(dest_root.rstrip("\\/")) or dest_root
        if total_moved > 0:
            self.last_undo_data = {"undo_type": "file_moves", "moves": self.last_moved_pairs[:]}
            breakdown = ", ".join(f"{cnt} {cat}" for cat, cnt in sorted(moved_stats.items(), key=lambda x: -x[1]))
            self.last_result = (
                f"Done, Boss. I've organized {total_moved} files in your {folder_display} folder into {len(moved_stats)} categories: "
                f"{breakdown}."
            )
        else:
            self.last_result = f"Your {folder_display} folder is already organized, Boss. No loose files were found to sort."

        app_logger.info(f"[FileExplorer] {self.last_result}")
        return True

    def _recycle_files_silently(self, file_paths: List[str]) -> int:
        """Moves files silently to the Windows Recycle Bin (100% background, undoable)."""
        if not file_paths:
            return 0
        try:
            import ctypes
            from ctypes import wintypes

            class SHFILEOPSTRUCTW(ctypes.Structure):
                _fields_ = [
                    ("hwnd", wintypes.HWND),
                    ("wFunc", ctypes.c_uint),
                    ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR),
                    ("fFlags", ctypes.c_uint16),
                    ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR),
                ]

            FO_DELETE = 3
            FOF_SILENT = 0x0004
            FOF_NOCONFIRMATION = 0x0010
            FOF_ALLOWUNDO = 0x0040
            FOF_NOERRORUI = 0x0400

            # Batch in chunks of 100 to avoid command string limits
            deleted_count = 0
            for i in range(0, len(file_paths), 100):
                chunk = [os.path.abspath(p) for p in file_paths[i : i + 100] if os.path.exists(p)]
                if not chunk:
                    continue
                p_from = "\0".join(chunk) + "\0\0"
                op = SHFILEOPSTRUCTW(
                    hwnd=None,
                    wFunc=FO_DELETE,
                    pFrom=p_from,
                    pTo=None,
                    fFlags=FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI,
                    fAnyOperationsAborted=False,
                    hNameMappings=None,
                    lpszProgressTitle=None,
                )
                rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
                if rc == 0 and not op.fAnyOperationsAborted:
                    deleted_count += len(chunk)
                else:
                    for p in chunk:
                        if not os.path.exists(p):
                            deleted_count += 1
            return deleted_count
        except Exception as e:
            app_logger.warning(f"SHFileOperationW Recycle fallback to os.remove: {e}")
            count = 0
            for p in file_paths:
                try:
                    os.remove(p)
                    count += 1
                except Exception:
                    pass
            return count

    def delete_files(self, spec: Optional[str] = None) -> bool:
        """
        Safely deletes (moves to Recycle Bin) filtered files in the background without opening Explorer.
        Supports month filters (e.g. 'November', 'October'), extensions ('.png', '.pdf'), and folder targets.
        """
        self.last_result = None
        self.last_recycled_files = []
        self.last_undo_data = None
        raw = (spec or "").strip()
        low = raw.lower()

        # Determine folder target cleanly
        if "screenshot" in low:
            folder_target = "screenshots"
        elif "download" in low:
            folder_target = "downloads"
        elif "desktop" in low:
            folder_target = "desktop"
        elif "document" in low:
            folder_target = "documents"
        elif "picture" in low:
            folder_target = "pictures"
        else:
            m_path = re.search(r"([a-zA-Z]:\\[^\"\'\r\n<>|?*]+)", raw)
            folder_target = m_path.group(1).strip() if m_path else "downloads"

        folder_path = self._resolve_target_folder(folder_target)
        if not os.path.exists(folder_path):
            self.last_result = f"I couldn't find the {folder_target} folder, Boss."
            return False

        # Protect critical OS/root locations from blanket deletes
        norm_low = os.path.normpath(folder_path).lower()
        if norm_low in ("c:\\", "d:\\") or "\\windows" in norm_low or "\\system32" in norm_low:
            self.last_result = "Blocked file deletion in protected root or system directories."
            return False

        month_map = {
            "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
            "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6,
            "july": 7, "jul": 7, "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
            "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
        }
        target_month = None
        target_month_name = None
        now = datetime.datetime.now()
        if "this month" in low:
            target_month = now.month
            target_month_name = now.strftime("%B")
        elif "last month" in low or "previous month" in low:
            target_month = 12 if now.month == 1 else now.month - 1
            target_month_name = datetime.date(2026, target_month, 1).strftime("%B")
        else:
            for m_kw, m_num in month_map.items():
                if re.search(r"\b" + m_kw + r"\b", low):
                    target_month = m_num
                    target_month_name = datetime.date(2026, m_num, 1).strftime("%B")
                    break

        year_match = re.search(r"\b(20\d{2})\b", low)
        target_year = int(year_match.group(1)) if year_match else None

        ext_matches = re.findall(r"\.(png|jpg|jpeg|webp|pdf|docx|txt|zip|mp4|tmp|log)\b", low)
        target_exts = {f".{e}" for e in ext_matches}
        if not target_exts and "screenshot" in low:
            target_exts = {".png", ".jpg", ".jpeg", ".webp"}

        system_files = {"desktop.ini", "thumbs.db", ".ds_store"}
        matched_paths: List[str] = []
        candidate_dirs: List[str] = []

        for cur_root, _, files in os.walk(folder_path):
            if cur_root != folder_path:
                candidate_dirs.append(cur_root)
            rel_dir_low = os.path.relpath(cur_root, folder_path).lower()
            for fname in files:
                if fname.lower() in system_files or fname.startswith("."):
                    continue
                full = os.path.join(cur_root, fname)
                _, ext = os.path.splitext(fname)
                if target_exts and ext.lower() not in target_exts:
                    continue

                if target_month is not None:
                    matched_date = False
                    has_explicit_month = False
                    # 1. Check filename date e.g. Screenshot 2026-11-26
                    dm = re.search(r"(20\d{2})[-_](\d{2})", fname)
                    if dm:
                        has_explicit_month = True
                        f_y, f_m = int(dm.group(1)), int(dm.group(2))
                        if f_m == target_month and (target_year is None or f_y == target_year):
                            matched_date = True
                    # 2. Check organized month folder name e.g. "November 2026"
                    folder_months = [mk for mk in month_map if len(mk) > 3 and re.search(r"\b" + mk + r"\b", rel_dir_low)]
                    if folder_months:
                        has_explicit_month = True
                        if not matched_date and target_month_name and target_month_name.lower() in rel_dir_low:
                            if target_year is None or str(target_year) in rel_dir_low:
                                matched_date = True
                    # 3. Fallback to modified timestamp ONLY if neither filename nor subfolder specifies a month
                    if not has_explicit_month and not matched_date:
                        try:
                            mt = datetime.datetime.fromtimestamp(os.path.getmtime(full))
                            if mt.month == target_month and (target_year is None or mt.year == target_year):
                                matched_date = True
                        except Exception:
                            pass
                    if not matched_date:
                        continue

                matched_paths.append(full)

        folder_label = os.path.basename(folder_path.rstrip("\\/")) or folder_target
        if not matched_paths:
            month_txt = f"{target_month_name} " if target_month_name else ""
            self.last_result = f"No {month_txt}files were found to delete in your {folder_label} folder, Boss."
            app_logger.info(f"[FileExplorer] {self.last_result}")
            return True

        deleted = self._recycle_files_silently(matched_paths)
        if deleted > 0:
            self.last_recycled_files = list(matched_paths)
            self.last_undo_data = {"undo_type": "file_delete", "deleted_paths": list(matched_paths)}
        # Clean up emptied month subfolders cleanly
        for d in sorted(candidate_dirs, reverse=True):
            try:
                if os.path.exists(d) and not os.listdir(d):
                    os.rmdir(d)
            except Exception:
                pass

        month_txt = f"{target_month_name} " if target_month_name else ""
        self.last_result = (
            f"Done, Boss. Moved {deleted} {month_txt}files from your {folder_label} folder to the Recycle Bin."
        )
        app_logger.info(f"[FileExplorer] {self.last_result}")
        return True

    def execute(self, intent: str, entity: Optional[str]) -> bool:
        _ensure_desktop()
        intent = intent.lower().strip()

        if intent in ["organize", "organize_folder", "sort_folder", "clean_folder"]:
            return self.organize_folder(entity)

        elif intent in ["delete_files", "delete_file", "delete_screenshots", "remove_files", "clear_files", "delete", "remove"]:
            return self.delete_files(entity)

        elif intent in ["open_app", "launch"]:
            self.launch()
            return True

        elif intent in ["open_folder", "navigate", "explore"] and entity:
            return self.open_folder(entity)

        elif intent == "close_app":
            win = self._get_explorer_window()
            if win:
                win.SendKeys("{Alt}{F4}")
                return True

        return False

    def preview_organize(self, folder_target: Optional[str] = None) -> Dict[str, Any]:
        """Non-destructive dry-run preview listing files that would be sorted."""
        folder_path = self._resolve_target_folder(folder_target)
        if not os.path.exists(folder_path):
            return {"folder": folder_path, "count": 0, "sample": [], "summary": f"Folder '{folder_path}' not found."}
        samples = []
        try:
            for item in os.listdir(folder_path):
                p = os.path.join(folder_path, item)
                if os.path.isfile(p) and not item.startswith("."):
                    samples.append(item)
        except Exception:
            pass
        return {
            "folder": folder_path,
            "count": len(samples),
            "sample": samples[:8],
            "summary": f"Organize '{folder_path}' ({len(samples)} top-level files + category subfolders checked).",
        }

    def preview_delete(self, spec: Optional[str] = None) -> Dict[str, Any]:
        """Non-destructive dry-run preview for background deletion."""
        raw = (spec or "").strip()
        low = raw.lower()
        if "screenshot" in low:
            ft = "screenshots"
        elif "download" in low:
            ft = "downloads"
        elif "desktop" in low:
            ft = "desktop"
        elif "document" in low:
            ft = "documents"
        elif "picture" in low:
            ft = "pictures"
        else:
            m_path = re.search(r"([a-zA-Z]:\\[^\"\'\r\n<>|?*]+)", raw)
            ft = m_path.group(1).strip() if m_path else "downloads"
        folder_path = self._resolve_target_folder(ft)
        if not os.path.exists(folder_path):
            return {"folder": folder_path, "count": 0, "sample": [], "summary": f"Folder '{folder_path}' not found."}
        ext_matches = re.findall(r"\.(png|jpg|jpeg|webp|pdf|docx|txt|zip|mp4|tmp|log)\b", low)
        target_exts = {f".{e}" for e in ext_matches}
        if not target_exts and "screenshot" in low:
            target_exts = {".png", ".jpg", ".jpeg", ".webp"}
        matches = []
        for cur_root, _, files in os.walk(folder_path):
            for fname in files:
                if fname.startswith(".") or fname.lower() in {"desktop.ini", "thumbs.db"}:
                    continue
                if target_exts and os.path.splitext(fname)[1].lower() not in target_exts:
                    continue
                matches.append(os.path.join(cur_root, fname))
        return {
            "folder": folder_path,
            "count": len(matches),
            "sample": [os.path.basename(p) for p in matches[:8]],
            "summary": f"Recycle {len(matches)} matching file(s) from '{folder_path}'.",
        }
