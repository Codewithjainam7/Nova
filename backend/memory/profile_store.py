import os
import re
import json
from pathlib import Path
from typing import Dict, Any, List, Optional
from backend.core.logger import app_logger

MEMORY_DIR = Path(__file__).resolve().parent
PROFILE_FILE = MEMORY_DIR / "profile_data.json"
KNOWN_CONTACTS_FILE = Path(__file__).resolve().parent.parent / "devices" / "known_contacts.json"

DEFAULT_PROFILE = {
    "user": {
        "name": "Jainam",
        "preferred_salutation": "Boss",
        "career_focus": "AI/ML Engineering, Autonomous Systems",
        "active_project": "NOVA AI (ADA - Autonomous Digital Assistant)",
        "preferred_messaging_platform": "whatsapp"
    },
    "contacts": {
        "manav": {
            "name": "Manav",
            "alias": "Vedya (WhatsApp only)",
            "type": "person",
            "role": "friend",
            "platforms": {"whatsapp": "Vedya", "instagram": "Manav", "telegram": "Manav", "default": "Manav"},
            "notes": "Close friend. Saved as Vedya strictly on WhatsApp. On Instagram and other apps his name is Manav."
        },
        "nandini": {
            "name": "Nandini",
            "alias": "Nandini",
            "type": "person",
            "role": "friend",
            "platforms": {"instagram": "Nandini", "whatsapp": "Nandini", "default": "Nandini"},
            "notes": "Saved as Nandini on both Instagram and WhatsApp."
        },
        "devisri": {
            "name": "Devisri",
            "alias": "Devisri",
            "type": "person",
            "role": "friend",
            "aliases": ["devisri", "devi", "devii"],
            "platforms": {"whatsapp": "Devisri", "instagram": "Devisri", "default": "Devisri"},
            "notes": "Close friend and college teammate (MCA group trio with Jainam and Nandini)."
        },
        "mca": {
            "name": "MCA Group",
            "alias": "Mca ❤️🩹🤞🏻🧿",
            "display_name": "Mca ❤️🩹🤞🏻🧿",
            "search_query": "Mca",
            "type": "group",
            "aliases": ["mca", "mca group", "mca grp", "trio group", "college trio"],
            "members": ["Jainam", "Nandini", "Devisri"],
            "platforms": {"whatsapp": "Mca ❤️🩹🤞🏻🧿", "whatsapp_search": "Mca", "default": "Mca ❤️🩹🤞🏻🧿"},
            "notes": "WhatsApp group containing Jainam, Nandini, and Devisri. Search ASCII 'Mca' in WhatsApp."
        }
    },
    "folders": {
        "antigravity projects": r"D:\ANTIGRAVITY PROJECTS",
        "antigravity": r"D:\ANTIGRAVITY PROJECTS",
        "envirolink": r"D:\ANTIGRAVITY PROJECTS\EnviroLink",
        "codexa": r"D:\ANTIGRAVITY PROJECTS\Codexa",
        "ai ui gen": r"D:\ANTIGRAVITY PROJECTS\AI UI GEN",
        "nova": r"D:\ANTIGRAVITY PROJECTS\Transfer_To_New_Laptop\NOVA_AI",
        "resumes": r"C:\Users\Jainam\Downloads\Documents",
        "documents": r"C:\Users\Jainam\Downloads\Documents",
        "downloads": r"C:\Users\Jainam\Downloads"
    },
    "rules": [
        "Always default to WhatsApp if no platform is mentioned for messaging.",
        "Never attempt to launch mobile apps (Instagram, WhatsApp, Telegram) as Windows desktop processes.",
        "Maintain a natural, warm, human-nuanced tone with proper capitalization and punctuation.",
        "Resolve WhatsApp groups by ASCII search prefix (e.g. 'mca group' -> search 'Mca' for 'Mca ❤️🩹🤞🏻🧿')."
    ],
    "preferences": {
        "browser": "Chrome",
        "communication_tone": "Warm, witty, articulate, human-like.",
        "phone_connection": "192.168.0.103:5555 (Wireless ADB)"
    }
}


def _extract_ascii_search_query(text: str) -> str:
    """Strips emojis and non-ASCII characters for reliable ADB WhatsApp search typing."""
    cleaned = "".join(ch for ch in (text or "") if 32 <= ord(ch) < 127)
    cleaned = " ".join(cleaned.split()).strip(" -_|:,.")
    return cleaned or (text or "").strip()


def _normalize_entity_query(raw: str) -> str:
    """Removes conversational noise around a contact or group reference."""
    t = (raw or "").lower().strip()
    t = re.sub(r'\b(?:on|in)\s+(?:whatsapp|instagram|insta|telegram|phone|mobile)\b', ' ', t)
    t = re.sub(r'\b(?:group|grp|chat|channel|bro|bhai|bhaiya|fast|quickly|now|please|pls|the|my|to|for)\b', ' ', t)
    return " ".join(t.split()).strip(" .,!?:;\"'")


class ProfileStore:
    """
    Persistent store for ADA's Core User Profile, Social Graph, Folders, and System Rules.
    Maintains immutable facts and high-confidence user preferences across reboots.
    """
    def __init__(self):
        self._ensure_file()

    def _ensure_file(self):
        if not os.path.exists(PROFILE_FILE):
            try:
                with open(PROFILE_FILE, "w", encoding="utf-8") as f:
                    json.dump(DEFAULT_PROFILE, f, indent=2, ensure_ascii=False)
            except Exception as e:
                app_logger.error(f"Failed to initialize profile_data.json: {e}")

    def get_profile(self) -> Dict[str, Any]:
        """Returns the complete user profile and social graph."""
        self._ensure_file()
        try:
            with open(PROFILE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            app_logger.error(f"Failed to read profile_data.json: {e}")
            return DEFAULT_PROFILE

    def save_profile(self, data: Dict[str, Any]):
        """Persists updated profile data to disk and synchronizes known contacts."""
        try:
            with open(PROFILE_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            self._sync_to_known_contacts(data)
        except Exception as e:
            app_logger.error(f"Failed to save profile_data.json: {e}")

    def _sync_to_known_contacts(self, profile: Dict[str, Any]):
        """Synchronizes contacts and groups to backend/devices/known_contacts.json for adb execution."""
        try:
            contacts = profile.get("contacts", {})
            mapping = {}
            for key, val in contacts.items():
                k_low = key.lower().strip()
                platforms = dict(val.get("platforms", {}))
                display_name = val.get("display_name") or val.get("alias") or val.get("name") or key
                search_query = val.get("search_query") or _extract_ascii_search_query(platforms.get("whatsapp", display_name))
                entry: Dict[str, Any] = dict(platforms)
                entry.setdefault("default", display_name)
                entry["display_name"] = display_name
                entry["search_query"] = search_query
                entry["type"] = val.get("type", "person")
                if val.get("aliases"):
                    entry["aliases"] = list(val["aliases"])
                if val.get("members"):
                    entry["members"] = list(val["members"])
                mapping[k_low] = entry

            with open(KNOWN_CONTACTS_FILE, "w", encoding="utf-8") as f:
                json.dump(mapping, f, indent=2, ensure_ascii=False)
        except Exception as e:
            app_logger.warning(f"Failed to sync known_contacts.json: {e}")

    def resolve_entity(self, query_or_name: str, platform: str = "whatsapp") -> Dict[str, Any]:
        """
        Resolves natural human mentions (nicknames, emoji groups, member descriptions)
        into exact display names and ASCII-safe search strings for ADB/messaging.
        """
        raw = (query_or_name or "").strip()
        plat = (platform or "whatsapp").lower().strip()
        if plat == "insta":
            plat = "instagram"
        if not raw:
            return {"matched": False, "key": "", "type": "person", "display_name": "", "search_query": "", "members": []}

        profile = self.get_profile()
        contacts = profile.get("contacts", {})
        raw_low = raw.lower()
        clean_low = _normalize_entity_query(raw)

        def _build_res(key: str, entry: Dict[str, Any]) -> Dict[str, Any]:
            platforms = entry.get("platforms", {})
            display = platforms.get(plat) or entry.get("display_name") or entry.get("alias") or entry.get("name") or key
            search_q = entry.get("search_query") if plat == "whatsapp" else None
            if not search_q:
                search_q = platforms.get(f"{plat}_search") or _extract_ascii_search_query(display)
            return {
                "matched": True,
                "key": key,
                "name": entry.get("name", key),
                "type": entry.get("type", "person"),
                "role": entry.get("role", "friend"),
                "display_name": display,
                "search_query": search_q,
                "members": entry.get("members", []),
                "notes": entry.get("notes", ""),
            }

        # 1. Exact key match (raw or normalized)
        for cand in (raw_low, clean_low):
            if cand and cand in contacts:
                return _build_res(cand, contacts[cand])

        # 2. Alias, platform display name, or search_query match
        for key, entry in contacts.items():
            candidates = [
                key.lower(),
                str(entry.get("name", "")).lower(),
                str(entry.get("alias", "")).lower(),
                str(entry.get("display_name", "")).lower(),
                str(entry.get("search_query", "")).lower(),
            ]
            candidates.extend(str(a).lower() for a in entry.get("aliases", []))
            candidates.extend(str(v).lower() for v in entry.get("platforms", {}).values())
            candidates = [c for c in candidates if c]
            if raw_low in candidates or (clean_low and clean_low in candidates):
                return _build_res(key, entry)

        # 3. Member-list disambiguation (e.g. "group with nandini and devisri")
        raw_words = set(re.findall(r"[a-z0-9]+", raw_low))
        best_group = None
        best_hits = 0
        for key, entry in contacts.items():
            members = [m.lower() for m in entry.get("members", [])]
            if not members:
                continue
            hits = sum(1 for m in members if m in raw_words or m in raw_low)
            if hits >= 2 and hits > best_hits:
                best_hits = hits
                best_group = (key, entry)
        if best_group:
            return _build_res(best_group[0], best_group[1])

        # 4. Word-boundary substring fallback against aliases/keys
        for key, entry in contacts.items():
            pool = [key] + list(entry.get("aliases", [])) + [entry.get("search_query", "")]
            for token in pool:
                tok = str(token).lower().strip()
                if len(tok) >= 3 and re.search(r'\b' + re.escape(tok) + r'\b', raw_low):
                    return _build_res(key, entry)

        return {
            "matched": False,
            "key": raw_low,
            "name": raw,
            "type": "person",
            "role": "unknown",
            "display_name": raw,
            "search_query": _extract_ascii_search_query(raw),
            "members": [],
            "notes": "",
        }

    def upsert_contact(
        self,
        name: str,
        alias: Optional[str] = None,
        platform: Optional[str] = None,
        notes: Optional[str] = None,
        role: Optional[str] = None,
        aliases: Optional[List[str]] = None,
    ):
        """Adds or updates a contact in the social graph."""
        profile = self.get_profile()
        contacts = profile.setdefault("contacts", {})
        key = name.lower().strip()

        entry = contacts.setdefault(key, {
            "name": name.strip(),
            "alias": alias.strip() if alias else name.strip(),
            "type": "person",
            "platforms": {},
            "notes": ""
        })

        if role:
            entry["role"] = role.strip().lower()
        if aliases:
            merged = list(dict.fromkeys([a.lower().strip() for a in entry.get("aliases", []) + aliases if a]))
            entry["aliases"] = merged
        if alias:
            clean_alias = alias.strip()
            entry["alias"] = clean_alias
            entry["display_name"] = clean_alias
            if platform:
                p_low = platform.lower().strip()
                entry.setdefault("platforms", {})[p_low] = clean_alias
                if p_low == "whatsapp":
                    entry["search_query"] = _extract_ascii_search_query(clean_alias)
                    entry["platforms"]["whatsapp_search"] = entry["search_query"]
            else:
                entry.setdefault("platforms", {})["default"] = clean_alias

        if notes:
            entry["notes"] = notes.strip()

        self.save_profile(profile)
        app_logger.info(f"[ProfileStore] Upserted contact '{name}' (alias: {entry.get('alias')})")

    def upsert_group(
        self,
        key: str,
        display_name: str,
        members: Optional[List[str]] = None,
        aliases: Optional[List[str]] = None,
        search_query: Optional[str] = None,
        notes: Optional[str] = None,
    ):
        """Adds or updates a WhatsApp/messaging group with emoji-safe search prefix and member list."""
        profile = self.get_profile()
        contacts = profile.setdefault("contacts", {})
        k_low = key.lower().strip()
        ascii_q = (search_query or _extract_ascii_search_query(display_name)).strip()

        existing = contacts.get(k_low, {})
        all_aliases = list(dict.fromkeys(
            [k_low]
            + [a.lower().strip() for a in existing.get("aliases", [])]
            + [a.lower().strip() for a in (aliases or [])]
        ))
        entry = {
            "name": existing.get("name") or f"{ascii_q} Group",
            "alias": display_name,
            "display_name": display_name,
            "search_query": ascii_q,
            "type": "group",
            "aliases": all_aliases,
            "members": members or existing.get("members", []),
            "platforms": {
                "whatsapp": display_name,
                "whatsapp_search": ascii_q,
                "default": display_name,
            },
            "notes": notes or existing.get("notes", ""),
        }
        contacts[k_low] = entry
        self.save_profile(profile)
        app_logger.info(f"[ProfileStore] Upserted group '{k_low}' -> '{display_name}' (search='{ascii_q}')")

    def get_folders(self) -> Dict[str, str]:
        """Returns configured named folders and project roots."""
        return dict(self.get_profile().get("folders", {}))

    def upsert_folder(self, alias: str, folder_path: str):
        """Registers a folder shortcut in profile memory."""
        profile = self.get_profile()
        profile.setdefault("folders", {})[alias.lower().strip()] = folder_path.strip()
        self.save_profile(profile)

    def merge_scanned_phone_data(
        self,
        phone_contacts: Optional[List[Dict[str, str]]] = None,
        whatsapp_chats: Optional[List[str]] = None,
    ) -> Dict[str, int]:
        """Safely imports scanned phone contacts and WhatsApp chats without overwriting custom aliases."""
        profile = self.get_profile()
        contacts = profile.setdefault("contacts", {})
        added_contacts = 0
        added_chats = 0

        existing_names = set()
        for k, v in contacts.items():
            existing_names.add(k.lower())
            existing_names.add(str(v.get("name", "")).lower())
            existing_names.add(str(v.get("display_name", "")).lower())
            for p_val in v.get("platforms", {}).values():
                existing_names.add(str(p_val).lower())

        for pc in (phone_contacts or []):
            cname = (pc.get("name") or "").strip()
            phone = (pc.get("phone") or "").strip()
            if not cname or len(cname) < 2:
                continue
            key = cname.lower()
            if key in contacts:
                if phone and not contacts[key].get("phone"):
                    contacts[key]["phone"] = phone
                continue
            ascii_q = _extract_ascii_search_query(cname)
            contacts[key] = {
                "name": cname,
                "alias": cname,
                "display_name": cname,
                "search_query": ascii_q,
                "type": "person",
                "phone": phone,
                "platforms": {"whatsapp": cname, "whatsapp_search": ascii_q, "default": cname},
                "notes": "Imported from Android phone contacts via ADB.",
            }
            existing_names.add(key)
            added_contacts += 1

        for chat_title in (whatsapp_chats or []):
            ct = (chat_title or "").strip()
            if not ct or ct.lower() in existing_names:
                continue
            ascii_q = _extract_ascii_search_query(ct)
            key = (ascii_q or ct).lower()
            if key in contacts or ct.lower() in existing_names:
                continue
            contacts[key] = {
                "name": ct,
                "alias": ct,
                "display_name": ct,
                "search_query": ascii_q,
                "type": "chat",
                "aliases": [a for a in [key, ct.lower()] if a],
                "platforms": {"whatsapp": ct, "whatsapp_search": ascii_q, "default": ct},
                "notes": "Imported from visible WhatsApp chat list via ADB.",
            }
            existing_names.add(ct.lower())
            added_chats += 1

        if added_contacts or added_chats:
            self.save_profile(profile)
        return {"added_contacts": added_contacts, "added_chats": added_chats}

    def update_preference(self, key: str, value: Any):
        """Updates a user preference setting."""
        profile = self.get_profile()
        profile.setdefault("preferences", {})[key] = value
        self.save_profile(profile)

    def add_rule(self, rule_text: str):
        """Appends a new persistent operating rule."""
        profile = self.get_profile()
        rules = profile.setdefault("rules", [])
        if rule_text not in rules:
            rules.append(rule_text)
            self.save_profile(profile)
            app_logger.info(f"[ProfileStore] Added rule: {rule_text}")

    def get_core_profile_prompt(self) -> str:
        """
        Formats permanent profile facts, social contacts, groups, and folder shortcuts for prompt injection.
        """
        profile = self.get_profile()
        user = profile.get("user", {})
        contacts = profile.get("contacts", {})
        folders = profile.get("folders", {})
        rules = profile.get("rules", [])

        lines = [
            f"User: {user.get('name', 'Jainam')} (Salutation: '{user.get('preferred_salutation', 'Boss')}')",
            f"Active Project: {user.get('active_project', 'NOVA AI (ADA)')}",
            f"Career Focus: {user.get('career_focus', 'AI/ML Engineering')}",
            f"Default Messaging Platform: {user.get('preferred_messaging_platform', 'whatsapp').capitalize()}",
            "Key Social Contacts & Groups:"
        ]

        for k, v in list(contacts.items())[:25]:
            ctype = v.get("type", "person")
            display = v.get("display_name") or v.get("alias") or v.get("name") or k
            sq = v.get("search_query", "")
            members = f" | Members: {', '.join(v['members'])}" if v.get("members") else ""
            search_hint = f" | Search='{sq}'" if sq and sq != display else ""
            notes = f" - {v.get('notes')}" if v.get("notes") else ""
            lines.append(f"  * [{ctype}] {v.get('name', k)} -> '{display}'{search_hint}{members}{notes}")

        if folders:
            lines.append("Known Project & File Folders:")
            for fk, fv in folders.items():
                lines.append(f"  * '{fk}' -> {fv}")

        if rules:
            lines.append("Permanent User Rules:")
            for r in rules:
                lines.append(f"  - {r}")

        return "\n".join(lines)


# Singleton instance
profile_store = ProfileStore()
