import ipaddress
import json
import os
import re
import socket
import sys
import threading
import time
import subprocess
from typing import Dict, Any, Optional, List
from backend.core.logger import app_logger

# Ensure all ADB and device commands run completely silent without flashing a console window on Windows
_orig_subprocess_run = subprocess.run
def _silent_subprocess_run(cmd, *args, **kwargs):
    if sys.platform == 'win32' and 'creationflags' not in kwargs:
        kwargs['creationflags'] = 0x08000000
    return _orig_subprocess_run(cmd, *args, **kwargs)
subprocess.run = _silent_subprocess_run

class DeviceManager:
    """Manages connections and commands to external devices (like Android phones via ADB)."""

    _adb_verified: bool = False
    _armed_usb_timestamps: Dict[str, float] = {}
    _arming_usb_serials: set = set()
    _last_connect_attempt: Dict[str, float] = {}
    _connect_backoff_s: Dict[str, float] = {}
    _last_discover_ts: float = 0.0
    _discover_backoff_s: float = 0.0

    def __init__(self):
        self.connected_devices = []
        self.devices_file = os.path.join(os.path.dirname(__file__), "known_devices.json")
        self._load_devices()

        # Use absolute path to the downloaded platform-tools
        self.adb_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "platform-tools", "adb.exe")
        self._check_adb()

    def _load_devices(self):
        if os.path.exists(self.devices_file):
            try:
                with open(self.devices_file, "r") as f:
                    self.connected_devices = json.load(f)
            except Exception:
                self.connected_devices = []

    def _save_devices(self):
        try:
            with open(self.devices_file, "w") as f:
                json.dump(self.connected_devices, f)
        except Exception:
            pass

    def _check_adb(self):
        if DeviceManager._adb_verified:
            return
        try:
            result = subprocess.run([self.adb_path, "version"], capture_output=True, text=True)
            if result.returncode == 0:
                DeviceManager._adb_verified = True
                app_logger.info("ADB found on system.")
            else:
                app_logger.warning("ADB command returned non-zero. ADB might not be installed.")
        except Exception as e:
            app_logger.warning(f"ADB not found in PATH: {e}. Please install Android platform-tools.")

    def pair(self, ip_port: str, code: str) -> bool:
        """Pair with an Android device over Wi-Fi using Android 11+ pairing code."""
        try:
            app_logger.info(f"Attempting to pair with device at {ip_port} using code {code}")
            result = subprocess.run([self.adb_path, "pair", ip_port, code], capture_output=True, text=True)
            if "successfully paired to" in result.stdout.lower():
                app_logger.info(f"Successfully paired to {ip_port}")
                return True
            else:
                app_logger.error(f"Failed to pair to {ip_port}: {result.stdout}")
                return False
        except Exception as e:
            app_logger.error(f"ADB pair exception: {e}")
            return False

    @staticmethod
    def _is_private_host_ip(ip: str) -> bool:
        """Returns True for valid private LAN/hotspot host IPv4 addresses (including .1 gateways)."""
        try:
            addr = ipaddress.IPv4Address(ip.strip())
        except Exception:
            return False
        if not addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_multicast:
            return False
        last_octet = addr.packed[-1]
        return last_octet not in (0, 255)

    @staticmethod
    def _probe_tcp_port(host: str, port: int = 5555, timeout: float = 0.35) -> bool:
        """Fast TCP reachability check so offline stale IPs never stall ADB discovery."""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(timeout)
                return sock.connect_ex((host, int(port))) == 0
        except Exception:
            return False

    def _record_connect_result(self, ip_port: str, ok: bool) -> None:
        now = time.monotonic()
        DeviceManager._last_connect_attempt[ip_port] = now
        if ok:
            DeviceManager._connect_backoff_s[ip_port] = 0.0
            DeviceManager._discover_backoff_s = 0.0
        else:
            prev = DeviceManager._connect_backoff_s.get(ip_port, 0.0)
            DeviceManager._connect_backoff_s[ip_port] = min(120.0, 15.0 if prev < 15.0 else prev * 2.0)

    def _can_retry_connect(self, ip_port: str) -> bool:
        wait_s = DeviceManager._connect_backoff_s.get(ip_port, 0.0)
        if wait_s <= 0.0:
            return True
        return (time.monotonic() - DeviceManager._last_connect_attempt.get(ip_port, 0.0)) >= wait_s

    def connect(self, ip_port: str) -> bool:
        """Connect to an Android device over Wi-Fi."""
        try:
            app_logger.info(f"Attempting to connect to device at {ip_port}")
            result = subprocess.run([self.adb_path, "connect", ip_port], capture_output=True, text=True, timeout=6)
            out_lower = (result.stdout or "").lower()
            if ("connected to" in out_lower or "already connected" in out_lower) and "unable to" not in out_lower and "failed" not in out_lower:
                app_logger.info(f"Successfully connected to {ip_port}")
                self._record_connect_result(ip_port, True)
                if ":" in ip_port:
                    host, _, new_port = ip_port.rpartition(":")
                    # Prune older dead random Wireless Debugging ports on the same host (keep fixed 5555)
                    if new_port.isdigit() and new_port != "5555":
                        self.connected_devices = [
                            d for d in self.connected_devices
                            if not (d.startswith(f"{host}:") and d.rpartition(":")[2] not in ("5555", new_port))
                        ]
                if ip_port in self.connected_devices:
                    self.connected_devices.remove(ip_port)
                self.connected_devices.insert(0, ip_port)
                self.connected_devices = self.connected_devices[:8]
                self._save_devices()
                return True
            else:
                self._record_connect_result(ip_port, False)
                app_logger.error(f"Failed to connect to {ip_port}: {result.stdout}")
                return False
        except Exception as e:
            self._record_connect_result(ip_port, False)
            app_logger.error(f"ADB connect exception: {e}")
            return False

    def _discover_mdns_endpoints(self) -> List[str]:
        """Discovers Android 11+ Wireless Debugging endpoints via `adb mdns services`."""
        endpoints: List[str] = []
        try:
            res = subprocess.run([self.adb_path, "mdns", "services"], capture_output=True, text=True, errors="replace", timeout=2.5)
            if not res.stdout:
                return endpoints
            for line in res.stdout.splitlines():
                m = re.search(r"\b(_adb-tls-connect\._tcp|_adb\._tcp)\s+(\d+\.\d+\.\d+\.\d+):(\d+)\b", line)
                if m:
                    ip, port = m.group(2), m.group(3)
                    if self._is_private_host_ip(ip):
                        ep = f"{ip}:{port}"
                        if ep not in endpoints:
                            endpoints.append(ep)
        except Exception as e:
            app_logger.debug(f"mDNS services lookup notice: {e}")
        return endpoints

    def discover_and_reconnect(self) -> list:
        """Reconnects to reachable known devices, mDNS Wireless Debugging, or Wi-Fi / Hotspot TCP/IP 5555."""
        now = time.monotonic()
        if DeviceManager._discover_backoff_s > 0.0 and (now - DeviceManager._last_discover_ts) < DeviceManager._discover_backoff_s:
            return []
        DeviceManager._last_discover_ts = now

        # 1. Try reachable known devices first (skipping unreachable stale IPs in <350ms)
        for dev in list(self.connected_devices):
            if ":" in dev:
                if not self._can_retry_connect(dev):
                    continue
                host, _, port_str = dev.rpartition(":")
                port = int(port_str) if port_str.isdigit() else 5555
                if not self._probe_tcp_port(host, port):
                    continue
                if self.connect(dev):
                    active = self.get_connected_devices(auto_discover=False)
                    if active:
                        return active

        # 2. Android 11+ Wireless Debugging mDNS discovery (_adb-tls-connect._tcp on dynamic ports)
        for ep in self._discover_mdns_endpoints():
            host, _, port_str = ep.rpartition(":")
            port = int(port_str) if port_str.isdigit() else 5555
            if not self._probe_tcp_port(host, port, timeout=0.5):
                continue
            if self.connect(ep):
                app_logger.info(f"[Auto-Discovery] Connected to Wireless Debugging mDNS device at {ep}")
                active = self.get_connected_devices(auto_discover=False)
                if active:
                    return active

        # 3. Collect Windows IPv4 Default Gateways + dynamic private ARP entries (covers 10.x, 172.16-31.x, 192.168.x hotspots)
        candidates: List[str] = []
        gateway_candidates: List[str] = []
        arp_candidates: List[str] = []
        local_ifaces = set()

        def _collect_candidate(target_list: List[str], ip: str):
            ip_clean = (ip or "").strip()
            if (
                ip_clean
                and ip_clean not in local_ifaces
                and ip_clean not in target_list
                and self._is_private_host_ip(ip_clean)
            ):
                target_list.append(ip_clean)

        try:
            res = subprocess.run(["arp", "-a"], capture_output=True, text=True, errors="replace", timeout=2)
            for line in res.stdout.splitlines():
                m_iface = re.search(r"Interface:\s*(\d+\.\d+\.\d+\.\d+)", line)
                if m_iface:
                    local_ifaces.add(m_iface.group(1))
                    continue
                parts = line.split()
                if len(parts) >= 3 and "dynamic" in line.lower():
                    _collect_candidate(arp_candidates, parts[0])
        except Exception as e:
            app_logger.debug(f"Auto-discovery scan exception: {e}")

        try:
            ip_res = subprocess.run(["ipconfig"], capture_output=True, text=True, errors="replace", timeout=2)
            in_gateway_block = False
            for line in ip_res.stdout.splitlines():
                if "Default Gateway" in line:
                    in_gateway_block = True
                    m_gw = re.search(r"Default Gateway.*?:\s*(\d+\.\d+\.\d+\.\d+)", line)
                    if m_gw:
                        _collect_candidate(gateway_candidates, m_gw.group(1))
                    continue
                if in_gateway_block:
                    # Windows prints IPv6 link-local gateway first and indents the IPv4 gateway on the next line
                    if ":" in line or not line.strip():
                        in_gateway_block = False
                    else:
                        m_cont = re.match(r"^\s+(\d+\.\d+\.\d+\.\d+)\s*$", line)
                        if m_cont:
                            _collect_candidate(gateway_candidates, m_cont.group(1))
        except Exception as e:
            app_logger.debug(f"Gateway lookup exception: {e}")

        for ip in gateway_candidates + arp_candidates:
            if ip not in local_ifaces and ip not in candidates:
                candidates.append(ip)

        for ip in candidates:
            if self._probe_tcp_port(ip, 5555):
                target = f"{ip}:5555"
                if self.connect(target):
                    app_logger.info(f"[Auto-Discovery] Re-discovered Android phone at {target}")
                    active = self.get_connected_devices(auto_discover=False)
                    if active:
                        return active

        # Exponential backoff when no phone is reachable (15s -> 30s -> 60s -> 120s) to stop log spam
        prev_d = DeviceManager._discover_backoff_s
        DeviceManager._discover_backoff_s = min(120.0, 15.0 if prev_d < 15.0 else prev_d * 2.0)
        return []

    def get_connected_devices(self, auto_discover: bool = True) -> list:
        offline_wireless = []
        try:
            result = subprocess.run([self.adb_path, "devices"], capture_output=True, text=True, timeout=5)
            devices = []
            for line in result.stdout.splitlines()[1:]:
                parts = line.split('\t')
                if len(parts) >= 2:
                    serial = parts[0].strip()
                    state = parts[1].strip().lower()
                    if state == "device":
                        devices.append(serial)
                    elif state == "offline" and ":" in serial:
                        offline_wireless.append(serial)
            if devices:
                if auto_discover:
                    usb_serials = [d for d in devices if ":" not in d]
                    has_fixed_5555 = any(d.endswith(":5555") for d in devices)
                    if usb_serials and not has_fixed_5555:
                        self._maybe_arm_usb_async(usb_serials[0])
                return devices
        except Exception:
            pass

        if auto_discover:
            for stale in offline_wireless:
                try:
                    subprocess.run([self.adb_path, "disconnect", stale], capture_output=True, text=True, timeout=2)
                except Exception:
                    pass
            return self.discover_and_reconnect()
        return []

    def get_battery_level(self, device_ip: Optional[str] = None) -> str:
        """Gets the battery level of the connected device."""
        active_devices = self.get_connected_devices()

        if not active_devices and not self.connected_devices:
            return "No device connected. Please pair or connect your phone first."

        target = device_ip
        if not target:
            if active_devices:
                target = active_devices[0]
            else:
                target = self.connected_devices[0]

        # Only attempt ADB reconnect if target is NOT already active (avoids connect() spam every 15s!)
        if ":" in target and target not in active_devices:
            if not self._can_retry_connect(target):
                return "Device offline (waiting before reconnect retry)."
            if not self.connect(target):
                return "Could not reconnect to device."

        try:
            result = subprocess.run(
                [self.adb_path, "-s", target, "shell", "dumpsys", "battery"],
                capture_output=True, text=True, timeout=5
            )
            for line in result.stdout.split('\n'):
                if "level:" in line:
                    level = line.split(":")[1].strip()
                    return f"{level}%"
            # If the daemon quietly dropped the wireless device mid-poll, try reconnecting once
            err_low = ((result.stderr or "") + (result.stdout or "")).lower()
            if ":" in target and ("not found" in err_low or "offline" in err_low) and self._can_retry_connect(target):
                self.connect(target)
            return "Could not read battery level."
        except Exception as e:
            app_logger.error(f"Failed to get battery: {e}")
            return f"Error reading battery: {e}"

    def is_locked(self, target: str) -> bool:
        """Returns True if the device screen is off, dozing, or showing keyguard/lockscreen."""
        try:
            res_p = subprocess.run([self.adb_path, "-s", target, "shell", "dumpsys", "power"], capture_output=True, text=True, timeout=5)
            if "mWakefulness=Awake" not in res_p.stdout:
                return True
            res_k = subprocess.run([self.adb_path, "-s", target, "shell", "dumpsys", "window", "policy"], capture_output=True, text=True, timeout=5)
            if "showing=true" in res_k.stdout:
                return True
            res_f = subprocess.run([self.adb_path, "-s", target, "shell", "dumpsys", "window", "displays"], capture_output=True, text=True, timeout=5)
            for line in res_f.stdout.splitlines():
                if "mCurrentFocus" in line:
                    if any(k in line for k in ["NotificationShade", "Keyguard", "StatusBar"]):
                        return True
        except Exception as e:
            app_logger.warning(f"Error checking lock state: {e}")
        return False

    def unlock_device(self, target: str):
        """Wakes up and unlocks an Android device if locked."""
        try:
            if not self.is_locked(target):
                app_logger.info(f"[{target}] Device already awake and unlocked.")
                return

            app_logger.info(f"[{target}] Device is locked/sleeping. Initiating wake and unlock...")
            res_p = subprocess.run([self.adb_path, "-s", target, "shell", "dumpsys", "power"], capture_output=True, text=True, timeout=5)
            if "mWakefulness=Awake" not in res_p.stdout:
                subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "26"], timeout=5)
                import time
                time.sleep(1.0)

            # Swipe up to show PIN pad
            subprocess.run([self.adb_path, "-s", target, "shell", "input", "swipe", "500", "1800", "500", "500", "200"], timeout=5)
            import time
            time.sleep(1.0)

            pin = os.getenv("ANDROID_PIN", "860000")
            if pin:
                subprocess.run([self.adb_path, "-s", target, "shell", "input", "text", pin], timeout=5)
                time.sleep(0.5)
                subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "66"], timeout=5)
                time.sleep(1.5)
            app_logger.info(f"[{target}] Unlock sequence completed.")
        except Exception as e:
            app_logger.error(f"Failed to unlock device: {e}")

    def _return_home_and_lock(self, target: str):
        """Returns Android to the Home screen and puts the screen back to lock after autonomous tasks."""
        try:
            app_logger.info(f"[{target}] Returning to Home screen and locking phone...")
            subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "3"], capture_output=True, timeout=5)
            time.sleep(0.6)
            if not self.is_locked(target):
                # KEYCODE_SLEEP (223) sleeps cleanly without toggling an already-sleeping screen awake
                res = subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "223"], capture_output=True, timeout=5)
                time.sleep(0.4)
                if res.returncode != 0 or not self.is_locked(target):
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "26"], capture_output=True, timeout=5)
        except Exception as e:
            app_logger.debug(f"[{target}] Return-home and re-lock notice: {e}")

    def dump_ui(self, target: str):
        """Dumps current on-screen UI hierarchy directly via exec-out and returns parsed ElementTree root."""
        try:
            res = subprocess.run([self.adb_path, "-s", target, "exec-out", "uiautomator", "dump", "/dev/tty"], capture_output=True, timeout=8)
            xml_bytes = res.stdout
            if xml_bytes and b"</hierarchy>" in xml_bytes:
                xml_bytes = xml_bytes[:xml_bytes.rfind(b"</hierarchy>") + len(b"</hierarchy>")]
                import xml.etree.ElementTree as ET
                return ET.fromstring(xml_bytes)
        except Exception as e:
            app_logger.warning(f"Fast dump_ui failed: {e}. Trying fallback...")

        try:
            subprocess.run([self.adb_path, "-s", target, "shell", "uiautomator", "dump", "/sdcard/ui_dump.xml"], capture_output=True, timeout=8)
            res2 = subprocess.run([self.adb_path, "-s", target, "shell", "cat", "/sdcard/ui_dump.xml"], capture_output=True, timeout=5)
            if res2.stdout and b"</hierarchy>" in res2.stdout:
                import xml.etree.ElementTree as ET
                return ET.fromstring(res2.stdout)
        except Exception as e:
            app_logger.warning(f"Fallback dump_ui failed: {e}")
        return None

    def _parse_bounds(self, bounds: str) -> Optional[tuple]:
        """Parses Android UI bounds '[x1,y1][x2,y2]' into (x1, y1, x2, y2)."""
        import re
        if not bounds:
            return None
        m = re.match(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', bounds)
        if m:
            return tuple(map(int, m.groups()))
        return None

    def get_node_center(self, node) -> Optional[tuple]:
        """Calculates center (x, y) coordinates from a node's bounds='[x1,y1][x2,y2]'."""
        if node is None:
            return None
        coords = self._parse_bounds(node.get("bounds", ""))
        if coords:
            x1, y1, x2, y2 = coords
            return (x1 + x2) // 2, (y1 + y2) // 2
        return None

    def find_node_by_id(self, root, resource_id: str):
        """Finds first XML node with matching resource-id."""
        if root is None:
            return None
        for n in root.iter("node"):
            if n.get("resource-id") == resource_id:
                return n
        return None

    def _find_first_node_by_ids(self, root, resource_ids: List[str]):
        """Returns the first XML node matching any resource-id using explicit None checks (leaf ET Elements are falsy)."""
        if root is None:
            return None
        for rid in resource_ids:
            node = self.find_node_by_id(root, rid)
            if node is not None:
                return node
        return None

    def resolve_contact_details(self, contact: str, app: str = "whatsapp") -> Dict[str, Any]:
        """Resolves saved aliases and ASCII search prefixes via ProfileStore with known_contacts.json fallback."""
        # Strip Instagram / multi-account bracketed suffix/prefix like "soulCutu [itx.jainam_]"
        raw = re.sub(r"\s*\[[^\]\s]{1,40}\]\s*", " ", (contact or "")).strip()
        if not raw:
            return {"search_query": "", "display_name": "", "type": "person"}

        try:
            from backend.memory.profile_store import profile_store
            resolved = profile_store.resolve_entity(raw, platform=app)
            if resolved.get("matched"):
                app_logger.info(f"Resolved contact/group '{raw}' -> display='{resolved['display_name']}', search='{resolved['search_query']}' ({app})")
                return resolved
        except Exception as e:
            app_logger.debug(f"ProfileStore resolve fallback: {e}")

        contacts_file = os.path.join(os.path.dirname(__file__), "known_contacts.json")
        if os.path.exists(contacts_file):
            try:
                with open(contacts_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                c_lower = raw.lower()
                if c_lower in data:
                    mapping = data[c_lower]
                    if isinstance(mapping, dict):
                        app_clean = app.lower().strip()
                        display = mapping.get("instagram" if app_clean in ["instagram", "insta"] else app_clean, mapping.get("default", raw))
                        search_q = mapping.get(f"{app_clean}_search") or mapping.get("search_query") or display
                        return {"search_query": search_q, "display_name": display, "type": mapping.get("type", "person")}
                    if isinstance(mapping, str):
                        return {"search_query": mapping, "display_name": mapping, "type": "person"}
            except Exception as e:
                app_logger.warning(f"Error reading known_contacts.json: {e}")

        ascii_q = "".join(ch for ch in raw if 32 <= ord(ch) < 127).strip() or raw
        return {"search_query": ascii_q, "display_name": raw, "type": "person"}

    def resolve_contact(self, contact: str, app: str = "whatsapp") -> str:
        """Resolves saved aliases for contacts and returns an ADB-safe search string."""
        return self.resolve_contact_details(contact, app=app).get("search_query", contact)

    def _sanitize_adb_text(self, text: str) -> str:
        """Sanitizes text for ADB shell input command, preserving capitalization, commas, and punctuation."""
        replacements = {
            '’': "'", '‘': "'", '“': '"', '”': '"',
            '—': '-', '–': '-', '…': '...'
        }
        for orig, rep in replacements.items():
            text = text.replace(orig, rep)

        clean = "".join([c for c in text if 32 <= ord(c) < 127])
        escaped = ""
        for ch in clean:
            if ch == " ":
                escaped += "%s"
            elif ch in ['\\', '"', "'", '?', '!', '&', ';', '(', ')', '<', '>', '|', '$', '`', '#', '*', '~']:
                escaped += f"\\{ch}"
            else:
                escaped += ch
        return escaped

    def get_foreground_app(self, target: str) -> str:
        """Returns the package name of the currently visible and focused application window."""
        try:
            res = subprocess.run(
                [self.adb_path, "-s", target, "shell", "dumpsys", "window", "displays"],
                capture_output=True, text=True, timeout=5
            )
            for line in res.stdout.splitlines():
                if "mCurrentFocus" in line:
                    import re
                    m = re.search(r'Window\{[0-9a-fA-F]+\s+u\d+\s+([a-zA-Z0-9_\.]+)', line)
                    if m:
                        return m.group(1)
                    if any(k in line for k in ["NotificationShade", "Keyguard", "StatusBar"]):
                        return "com.android.systemui"

            res_top = subprocess.run(
                [self.adb_path, "-s", target, "shell", "dumpsys", "activity", "top"],
                capture_output=True, text=True, timeout=5
            )
            for line in res_top.stdout.splitlines():
                line = line.strip()
                if line.startswith("ACTIVITY "):
                    parts = line.split()
                    if len(parts) >= 2:
                        return parts[1].split("/")[0]
        except Exception as e:
            app_logger.warning(f"Failed to get foreground app: {e}")
        return ""

    def ensure_foreground_app(self, target: str, package: str, max_retries: int = 3) -> bool:
        """
        State Awareness Guard:
        Verifies if the specified package is actively in the foreground.
        If the user closed it, pressed home, or switched apps, ADA automatically
        re-launches or brings it back to the foreground before performing any input.
        """
        import time
        for attempt in range(max_retries):
            fg = self.get_foreground_app(target)
            if package in fg:
                return True
            app_logger.info(f"Target app '{package}' not in foreground (currently '{fg}'). Restoring app to foreground (attempt {attempt+1}/{max_retries})...")
            # Wake and unlock if needed
            self.unlock_device(target)
            # Re-launch package
            subprocess.run(
                [self.adb_path, "-s", target, "shell", "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1"],
                capture_output=True, text=True, timeout=10
            )
            time.sleep(2.0)
        return package in self.get_foreground_app(target)

    def hide_keyboard_if_shown(self, target: str):
        """Dismisses the on-screen soft keyboard if active so UI buttons are not obscured by the keyboard's Next Line key."""
        try:
            for _ in range(2):
                res = subprocess.run([self.adb_path, "-s", target, "shell", "dumpsys", "input_method"], capture_output=True, text=True, timeout=5, encoding="utf-8", errors="replace")
                if res.stdout and "mInputShown=true" in res.stdout:
                    # In Android, when the IME soft keyboard is shown, keyevent 4 (BACK) is consumed
                    # exclusively by the IME to close itself, without popping the activity.
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "4"], timeout=5)
                    time.sleep(0.5)
                else:
                    break
        except Exception as e:
            app_logger.warning(f"Failed to hide soft keyboard: {e}")

    def _match_whatsapp_result_node(self, ui_root, search_query: str, display_name: Optional[str] = None, min_y: int = 0):
        """
        Locates the best WhatsApp search result node STRICTLY below the search input box
        so ADA never accidentally matches or re-taps com.whatsapp:id/search_input itself.
        """
        if ui_root is None:
            return None

        ignored_ids = {
            "com.whatsapp:id/search_input",
            "com.whatsapp:id/search_src_text",
            "com.whatsapp:id/search_toolbar",
            "com.whatsapp:id/search_back_btn",
            "com.whatsapp:id/search_clear_btn",
        }
        q_low = (search_query or "").strip().lower()
        d_low = (display_name or search_query or "").strip().lower()
        preferred_ids = {
            "com.whatsapp:id/conversations_row_contact_name",
            "com.whatsapp:id/contact_row_container",
            "com.whatsapp:id/result_list_row_title",
        }

        exact_match = None
        prefix_match = None
        fallback_row = None

        for node in ui_root.iter("node"):
            rid = node.get("resource-id", "")
            if rid in ignored_ids:
                continue
            center = self.get_node_center(node)
            if center and min_y > 0 and center[1] <= min_y:
                continue

            txt = (node.get("text") or "").strip()
            desc = (node.get("content-desc") or "").strip()
            combined_low = f"{txt} {desc}".strip().lower()
            if "ask meta ai" in combined_low or "meta ai" == txt.lower():
                continue

            if rid == "com.whatsapp:id/contact_row_container" and fallback_row is None:
                fallback_row = node

            if not combined_low:
                continue

            matches_display = bool(d_low and (d_low == txt.lower() or d_low in combined_low))
            matches_query = bool(q_low and (txt.lower() == q_low or txt.lower().startswith(q_low) or q_low in combined_low))

            if matches_display and (rid in preferred_ids or node.get("clickable") == "true" or txt):
                exact_match = node
                break
            if matches_query and (rid in preferred_ids or prefix_match is None):
                prefix_match = node

        if exact_match is not None:
            return exact_match
        if prefix_match is not None:
            return prefix_match
        return fallback_row

    def _clear_whatsapp_search_text(self, target: str, ui_state, current_text: str):
        """Clears stale search text before typing once so WhatsApp search never concatenates names."""
        clear_btn = self.find_node_by_id(ui_state, "com.whatsapp:id/search_clear_btn")
        if clear_btn is not None:
            coords = self.get_node_center(clear_btn)
            if coords:
                subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", str(coords[0]), str(coords[1])])
                time.sleep(0.4)
                return

        # Select-all fallback / backspaces
        subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "123"])  # MOVE_END
        del_count = min(len(current_text) + 2, 40)
        for _ in range(del_count):
            subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "67"])  # DEL

    def _open_whatsapp_chat(self, target: str, contact: str, display_name: Optional[str] = None, max_attempts: int = 4) -> bool:
        """
        State-Aware Self-Healing Navigator:
        Ensures WhatsApp is in the foreground and reliably navigates into the chat thread
        with the specified contact/group without double-typing into search_input.
        """
        import time
        contact_clean = (contact or "").strip()
        if not contact_clean:
            app_logger.warning("[WhatsApp] Refusing navigation: Contact name is empty.")
            return False

        target_display = (display_name or contact_clean).strip()
        package = "com.whatsapp"
        typed_once = False

        for attempt in range(max_attempts):
            if not self.ensure_foreground_app(target, package):
                app_logger.warning(f"Attempt {attempt+1}: WhatsApp not in foreground.")
                time.sleep(1.0)
                continue

            ui_state = self.dump_ui(target)
            if ui_state is None:
                time.sleep(1.0)
                continue

            # State 1: Are we ALREADY in the correct chat thread?
            chat_name_node = self.find_node_by_id(ui_state, "com.whatsapp:id/conversation_contact_name")
            if chat_name_node is not None:
                chat_name = (chat_name_node.get("text") or "").strip()
                if contact_clean.lower() in chat_name.lower() or target_display.lower() in chat_name.lower():
                    app_logger.info(f"Confirmed in chat thread with '{chat_name}'.")
                    return True
                app_logger.info(f"Currently in chat with '{chat_name}', expected '{target_display}'. Pressing BACK...")
                subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "4"])
                time.sleep(1.0)
                continue

            # State 2: Are we in the Search Screen?
            search_input = self._find_first_node_by_ids(
                ui_state, ["com.whatsapp:id/search_input", "com.whatsapp:id/search_src_text"]
            )
            if search_input is not None:
                search_bounds = self._parse_bounds(search_input.get("bounds", ""))
                search_bottom = search_bounds[3] if search_bounds else 320
                existing_text = (search_input.get("text") or "").strip()
                placeholder_values = {"search", "search...", "search…", "ask meta ai or search"}
                has_real_text = bool(existing_text) and existing_text.lower() not in placeholder_values

                if not typed_once:
                    if has_real_text and existing_text.lower() != contact_clean.lower():
                        self._clear_whatsapp_search_text(target, ui_state, existing_text)
                        has_real_text = False

                    if has_real_text and existing_text.lower() == contact_clean.lower():
                        app_logger.info(f"[WhatsApp] Search box already contains '{existing_text}'. Skipping duplicate typing.")
                        typed_once = True
                    else:
                        s_coords = self.get_node_center(search_input)
                        if s_coords:
                            subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", str(s_coords[0]), str(s_coords[1])])
                            time.sleep(0.3)
                        app_logger.info(f"In WhatsApp Search screen. Typing contact '{contact_clean}'...")
                        contact_safe = self._sanitize_adb_text(contact_clean)
                        subprocess.run([self.adb_path, "-s", target, "shell", "input", "text", contact_safe])
                        typed_once = True
                        time.sleep(1.4)
                else:
                    time.sleep(0.6)

                # Hide keyboard before scanning & tapping so results below aren't obscured
                self.hide_keyboard_if_shown(target)
                time.sleep(0.4)

                ui_results = self.dump_ui(target)
                contact_target_node = self._match_whatsapp_result_node(
                    ui_results, search_query=contact_clean, display_name=target_display, min_y=search_bottom + 10
                )

                if contact_target_node is not None:
                    coords = self.get_node_center(contact_target_node)
                    if coords:
                        app_logger.info(f"[WhatsApp] Tapping search result at {coords} (min_y={search_bottom})...")
                        subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", str(coords[0]), str(coords[1])])
                        time.sleep(1.5)
                        ui_verify = self.dump_ui(target)
                        conv = self.find_node_by_id(ui_verify, "com.whatsapp:id/conversation_contact_name")
                        if conv is not None:
                            conv_txt = (conv.get("text") or "").lower()
                            if contact_clean.lower() in conv_txt or target_display.lower() in conv_txt:
                                return True
                continue

            # State 3: Are we on WhatsApp Main Home / Chat List?
            found_contact_node = None
            for node in ui_state.iter("node"):
                if node.get("resource-id") == "com.whatsapp:id/conversations_row_contact_name":
                    node_text = (node.get("text") or "").strip().lower()
                    if target_display.lower() in node_text or contact_clean.lower() in node_text:
                        found_contact_node = node
                        break

            if found_contact_node is not None:
                coords = self.get_node_center(found_contact_node)
                if coords:
                    app_logger.info(f"Contact '{target_display}' found directly on chat list at {coords}. Tapping...")
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", str(coords[0]), str(coords[1])])
                    time.sleep(1.5)
                    ui_verify = self.dump_ui(target)
                    if ui_verify is not None and self.find_node_by_id(ui_verify, "com.whatsapp:id/conversation_contact_name") is not None:
                        return True
                    continue

            # 3b: Tap search bar (Reset typed_once when entering fresh search screen)
            search_bar = self._find_first_node_by_ids(
                ui_state, ["com.whatsapp:id/search_bar_inner_layout", "com.whatsapp:id/my_search_bar"]
            )
            if search_bar is not None:
                coords = self.get_node_center(search_bar)
                typed_once = False
                if coords:
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", str(coords[0]), str(coords[1])])
                else:
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", "617", "342"])
                time.sleep(1.2)
                continue

            # State 4: Unknown screen within WhatsApp -> Press BACK to recover to main home
            app_logger.info("WhatsApp in non-home state. Navigating back to home...")
            subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "4"])
            time.sleep(1.0)

        return False

    def _open_instagram_chat(self, target: str, contact: str, max_attempts: int = 4) -> bool:
        """
        State-Aware Self-Healing Navigator for Instagram:
        Ensures Instagram is in foreground, navigates to Direct Inbox, searches or locates
        the contact chat, and enters the chat thread without any risk of opening Notifications.
        """
        import time
        contact_clean = re.sub(r"\s*\[[^\]\s]{1,40}\]\s*", " ", (contact or "")).strip()
        if not contact_clean:
            app_logger.warning("[Instagram] Refusing navigation: Contact name is empty.")
            return False

        contact = contact_clean
        package = "com.instagram.android"

        for attempt in range(max_attempts):
            if not self.ensure_foreground_app(target, package):
                app_logger.warning(f"Attempt {attempt+1}: Instagram not in foreground.")
                time.sleep(1.0)
                continue

            ui_state = self.dump_ui(target)
            if ui_state is None:
                time.sleep(1.0)
                continue

            # State 1: Are we ALREADY in a chat thread with the contact?
            composer = self.find_node_by_id(ui_state, "com.instagram.android:id/row_thread_composer_edittext")
            if composer is not None:
                for node in ui_state.iter("node"):
                    txt = node.get("text", "")
                    if contact.lower() in txt.lower():
                        app_logger.info(f"Confirmed in Instagram chat thread with '{contact}'.")
                        return True
                title_node = self._find_first_node_by_ids(
                    ui_state, ["com.instagram.android:id/action_bar_title", "com.instagram.android:id/thread_title"]
                )
                if title_node is not None:
                    t_txt = title_node.get("text", "")
                    if contact.lower() in t_txt.lower():
                        app_logger.info(f"Confirmed in Instagram chat thread with '{t_txt}'.")
                        return True
                    else:
                        app_logger.info(f"Currently in chat with '{t_txt}', expected '{contact}'. Pressing BACK...")
                        subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "4"])
                        time.sleep(1.0)
                        continue
                return True

            # State 2: Are we in the "New Message" / DM Search screen?
            new_msg_search = self._find_first_node_by_ids(
                ui_state,
                [
                    "com.instagram.android:id/search_edit_text",
                    "com.instagram.android:id/search_bar_real_text_view",
                    "com.instagram.android:id/recipients_search_edit_text",
                ],
            )
            if new_msg_search is not None:
                search_bounds = self._parse_bounds(new_msg_search.get("bounds", ""))
                search_bottom = search_bounds[3] if search_bounds else 320
                existing_txt = (new_msg_search.get("text") or "").strip()
                ig_placeholders = {"search", "search...", "search…", "to:", "to", "ask meta ai or search"}
                app_logger.info(f"In Instagram New Message screen. Searching '{contact}'...")
                coords = self.get_node_center(new_msg_search)
                if coords:
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", str(coords[0]), str(coords[1])])
                    time.sleep(0.4)
                if existing_txt and existing_txt.lower() not in ig_placeholders and contact.lower() != existing_txt.lower():
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "123"])
                    for _ in range(min(len(existing_txt) + 2, 40)):
                        subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "67"])
                    existing_txt = ""
                if contact.lower() != existing_txt.lower():
                    contact_safe = self._sanitize_adb_text(contact)
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "text", contact_safe])
                    time.sleep(2.0)

                ui_results = self.dump_ui(target)
                if ui_results is not None:
                    target_row = None
                    fallback_row = None
                    preferred_ig_ids = {
                        "com.instagram.android:id/row_user_primary_name",
                        "com.instagram.android:id/row_user_secondary_name",
                        "com.instagram.android:id/row_search_user_username",
                        "com.instagram.android:id/row_inbox_username",
                    }
                    for node in ui_results.iter("node"):
                        rid = node.get("resource-id", "")
                        if "search" in rid and "edit" in rid:
                            continue
                        center = self.get_node_center(node)
                        if center and search_bottom > 0 and center[1] <= search_bottom:
                            continue
                        txt = (node.get("text") or "").strip()
                        desc = (node.get("content-desc") or "").strip()
                        if contact.lower() in txt.lower() or contact.lower() in desc.lower():
                            if rid in preferred_ig_ids:
                                target_row = node
                                break
                            if fallback_row is None and (txt or desc):
                                fallback_row = node
                    chosen = target_row if target_row is not None else fallback_row
                    if chosen is not None:
                        coords = self.get_node_center(chosen)
                        if coords:
                            subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", str(coords[0]), str(coords[1])])
                            time.sleep(1.5)
                            return True
                continue

            # State 3: Are we in Instagram Direct Inbox?
            inbox_bar = self.find_node_by_id(ui_state, "com.instagram.android:id/direct_inbox_action_bar")
            new_msg_btn = None
            for node in ui_state.iter("node"):
                desc_low = (node.get("content-desc") or "").strip().lower()
                if desc_low in ("new message", "new chat", "compose"):
                    new_msg_btn = node
                    break

            if inbox_bar is not None or new_msg_btn is not None:
                # 3a: Check if contact is ALREADY visible in the active DM inbox list!
                for node in ui_state.iter("node"):
                    txt = (node.get("text") or "").strip()
                    rid = node.get("resource-id", "")
                    center = self.get_node_center(node)
                    in_list_y = (center is None or center[1] > 260)
                    if txt and in_list_y and contact.lower() in txt.lower() and (
                        rid in ["com.instagram.android:id/row_inbox_username", "com.instagram.android:id/row_inbox_digest"]
                        or "row_inbox" in rid
                    ):
                        coords = self.get_node_center(node)
                        if coords:
                            app_logger.info(f"Contact '{contact}' found directly in DM inbox list at {coords}. Tapping...")
                            subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", str(coords[0]), str(coords[1])])
                            time.sleep(1.5)
                            return True

                # 3b: Tap 'New Message' button
                if new_msg_btn is not None:
                    coords = self.get_node_center(new_msg_btn)
                    if coords:
                        app_logger.info(f"Tapping New Message button at {coords}...")
                        subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", str(coords[0]), str(coords[1])])
                        time.sleep(1.5)
                        continue

            # State 4: On Instagram Home Feed or other tab? Look for direct_tab on bottom bar
            direct_tab = self.find_node_by_id(ui_state, "com.instagram.android:id/direct_tab")
            if direct_tab is not None:
                coords = self.get_node_center(direct_tab)
                if coords:
                    app_logger.info(f"Tapping Direct tab on bottom bar at {coords}...")
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", str(coords[0]), str(coords[1])])
                    time.sleep(1.5)
                    continue

            # Fallback: Launch Direct Inbox intent
            app_logger.info("Launching instagram://direct-inbox intent...")
            subprocess.run([self.adb_path, "-s", target, "shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", "instagram://direct-inbox"])
            time.sleep(2.0)

        return False

    def execute_action(self, intent: str, entity: str, **kwargs) -> str:
        """Executes a semantic action on the primary connected device."""
        intent = (intent or "").strip().lower().replace(" ", "_")
        if intent == "arm_wireless":
            return self.arm_wireless_adb().get("message", "Wireless ADB check completed.")

        active_devices = self.get_connected_devices()

        if not active_devices:
            active_devices = self.discover_and_reconnect()

        if not active_devices:
            return "Cannot execute action. No phone is currently connected. Please ensure Wireless Debugging is active or connect via USB."

        target = active_devices[0]

        # Ensure connected
        if ":" in target:
            success = self.connect(target)
            if not success:
                active_devices = self.discover_and_reconnect()
                if active_devices:
                    target = active_devices[0]
                else:
                    return "Cannot execute action. Failed to connect to device."

        if intent in ("get_battery", "get_status", "getstatus", "phone_status", "battery", "status"):
            level = self.get_battery_level(target)
            return f"Your phone battery is currently at {level}."

        if intent == "open_app":
            if not entity:
                return "Cannot open app. No application or file name specified."

            # Redirect to play_media if a search/play query is specified
            media_query = kwargs.get("entity_2") or kwargs.get("query")
            if media_query and entity.lower() in ("youtube", "spotify"):
                return self.execute_action("play_media", media_query, app=entity, **kwargs)

            # Check if entity is actually a file name
            import os
            _, ext = os.path.splitext(entity)
            if ext and ext.lower() in (".png", ".jpg", ".jpeg", ".pdf", ".txt", ".gif", ".mp4", ".mp3", ".doc", ".docx", ".xls", ".xlsx"):
                try:
                    self.unlock_device(target)
                    import mimetypes
                    mime_type, _ = mimetypes.guess_type(entity)
                    if not mime_type:
                        if ext.lower() in (".png", ".jpg", ".jpeg", ".gif"):
                            mime_type = "image/*"
                        elif ext.lower() == ".pdf":
                            mime_type = "application/pdf"
                        elif ext.lower() == ".txt":
                            mime_type = "text/plain"
                        else:
                            mime_type = "*/*"

                    file_uri = f"file:///sdcard/Download/{entity}"
                    cmd = [self.adb_path, "-s", target, "shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", file_uri, "-t", mime_type]
                    app_logger.info(f"[{target}] Opening file {entity} with command: {' '.join(cmd)}")
                    result = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
                    if result.returncode == 0:
                        return f"Successfully opened {entity} on your phone."
                    else:
                        return f"Failed to open file {entity} on phone: {result.stderr or result.stdout}"
                except Exception as e:
                    return f"Failed to open file {entity}: {e}"

            app_package_map = {
                "spotify": "com.spotify.music",
                "youtube": "com.google.android.youtube",
                "chrome": "com.android.chrome",
                "maps": "com.google.android.apps.maps",
                "calculator": "com.google.android.calculator",
                "files": "com.google.android.apps.nbu.files",
                "google files": "com.google.android.apps.nbu.files",
                "downloads": "com.android.providers.downloads.ui",
                "instagram": "com.instagram.android",
                "whatsapp": "com.whatsapp",
                "telegram": "org.telegram.messenger"
            }
            package = app_package_map.get(entity.lower(), entity.lower())
            try:
                self.unlock_device(target)
                result = subprocess.run(
                    [self.adb_path, "-s", target, "shell", "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1"],
                    capture_output=True, text=True, timeout=15
                )
                if "monkey aborted" in result.stdout.lower() or result.returncode != 0:
                    return f"Failed to open {entity} on phone: app package '{package}' is not installed or not launchable."
                return f"Successfully opened {entity} on your phone."
            except Exception as e:
                return f"Failed to open {entity} on phone: {e}"

        if intent == "play_media":
            try:
                # Use Android's built-in media search intent to play songs
                query = entity.lower()
                target_app = kwargs.get("app", "").lower()
                package = None

                if "youtube" in target_app or "youtube" in query:
                    package = "com.google.android.youtube"
                    query = query.replace("on youtube", "").replace("in youtube", "").replace("youtube", "").strip()
                elif "spotify" in target_app or "spotify" in query:
                    package = "com.spotify.music"
                    query = query.replace("on spotify", "").replace("in spotify", "").replace("spotify", "").strip()
                else:
                    # Default to Spotify for generic play commands
                    package = "com.spotify.music"

                if not query:
                    query = entity

                self.unlock_device(target)

                cmd = [self.adb_path, "-s", target, "shell", "am", "start", "-a", "android.media.action.MEDIA_PLAY_FROM_SEARCH"]
                if package:
                    cmd.extend(["-p", package])
                cmd.extend(["-e", "query", query])

                subprocess.run(cmd, capture_output=True, text=True)

                # If YouTube, we need to inject a DPAD_DOWN and ENTER to actually click the first video
                if package == "com.google.android.youtube":
                    import time
                    time.sleep(3.0)
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "20"]) # DPAD DOWN
                    time.sleep(0.5)
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "20"]) # DPAD DOWN
                    time.sleep(0.5)
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "66"]) # ENTER
                elif package == "com.spotify.music":
                    import time
                    time.sleep(3.0)
                    # For Spotify, tapping the first result (Y=460) is much more reliable than DPAD since the keyboard traps it
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", "500", "460"])

                return f"Playing {query} on your phone."
            except Exception as e:
                return f"Failed to play media: {e}"
        if intent == "search":
            try:
                self.unlock_device(target)
                if "on youtube" in entity.lower():
                    query = entity.lower().replace("on youtube", "").strip()
                    if not query:
                        query = entity
                    subprocess.run([
                        self.adb_path, "-s", target, "shell", "am", "start",
                        "-a", "android.intent.action.SEARCH",
                        "-p", "com.google.android.youtube",
                        "-e", "query", query
                    ])
                    return f"Searching for {query} on YouTube."
                else:
                    subprocess.run([
                        self.adb_path, "-s", target, "shell", "am", "start",
                        "-a", "android.intent.action.WEB_SEARCH",
                        "-e", "query", entity
                    ])
                    return f"Searching for {entity} on your phone."
            except Exception as e:
                return f"Failed to search: {e}"

        if intent == "send_message":
            contact = re.sub(r"\s*\[[^\]\s]{1,40}\]\s*", " ", (entity or "")).strip()
            if not contact:
                app_logger.warning(f"[{target}] send_message rejected: No recipient contact specified.")
                return "Cannot send message: No recipient contact was specified."
            unlocked = False
            try:
                self.unlock_device(target)
                unlocked = True
                message = kwargs.get("message", "")
                raw_app = kwargs.get("app", "whatsapp")
                app = raw_app.lower() if raw_app else "whatsapp"
                if not app or app in ["messaging", "phone", "default", "none"]:
                    app = "whatsapp"

                pkg_map = {
                    "whatsapp": "com.whatsapp",
                    "telegram": "org.telegram.messenger",
                    "instagram": "com.instagram.android"
                }
                package = pkg_map.get(app, "com.whatsapp")

                app_logger.info(f"[{target}] State-Aware {app} message to '{contact}': {message}")
                import time

                # Step 1: Ensure target app is launched and focused
                if not self.ensure_foreground_app(target, package):
                    return f"Failed to bring {app.capitalize()} to foreground on phone."
                time.sleep(1.0)

                if app == "telegram":
                    # Tap Search Icon (Top Right)
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", "950", "150"])
                    time.sleep(1.0)

                    self.ensure_foreground_app(target, package)
                    contact_safe = self._sanitize_adb_text(contact)
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "text", contact_safe])
                    time.sleep(2.0)

                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "4"])
                    time.sleep(1.0)

                    self.ensure_foreground_app(target, package)
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", "500", "350"])
                    time.sleep(1.5)

                    self.ensure_foreground_app(target, package)
                    message_safe = self._sanitize_adb_text(message)
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "text", message_safe], timeout=15)
                    time.sleep(1.5)

                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "4"])
                    time.sleep(1.0)

                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", "980", "2250"])
                    time.sleep(1.0)
                    return f"Successfully sent Telegram message to {contact}."

                elif app == "instagram":
                    resolved_contact = self.resolve_contact(contact, "instagram")
                    app_logger.info(f"[{target}] Navigating to Instagram chat with '{resolved_contact}'...")

                    chat_ready = self._open_instagram_chat(target, resolved_contact)
                    if not chat_ready:
                        return f"Failed to locate or open Instagram chat for {resolved_contact}."

                    if not self.ensure_foreground_app(target, package):
                        return "Interrupted: Instagram lost focus."

                    # Find composer edittext
                    ui_chat = self.dump_ui(target)
                    composer = self.find_node_by_id(ui_chat, "com.instagram.android:id/row_thread_composer_edittext") if ui_chat is not None else None
                    if composer is not None:
                        coords = self.get_node_center(composer)
                        if coords:
                            subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", str(coords[0]), str(coords[1])])
                    else:
                        subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", "382", "2300"])
                    time.sleep(0.8)

                    if not self.ensure_foreground_app(target, package):
                        return "Interrupted: Instagram lost focus."

                    # Type the message
                    message_safe = self._sanitize_adb_text(message)
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "text", message_safe], timeout=15)
                    time.sleep(1.0)

                    # Hide keyboard
                    self.hide_keyboard_if_shown(target)
                    time.sleep(0.8)

                    if not self.ensure_foreground_app(target, package):
                        return "Interrupted: Instagram lost focus."

                    # Find and tap Send button
                    ui_send = self.dump_ui(target)
                    send_btn = None
                    if ui_send is not None:
                        send_btn = self.find_node_by_id(ui_send, "com.instagram.android:id/row_thread_composer_send_button_background")
                        if send_btn is None:
                            for node in ui_send.iter("node"):
                                if node.get("content-desc") == "Send" or node.get("text") == "Send":
                                    send_btn = node
                                    break
                    if send_btn is not None:
                        coords = self.get_node_center(send_btn)
                        if coords:
                            subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", str(coords[0]), str(coords[1])])
                    else:
                        subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", "988", "2300"])
                    time.sleep(1.0)
                    return f"Successfully sent Instagram message to {resolved_contact}."

                else:
                    # Default to WhatsApp
                    details = self.resolve_contact_details(contact, "whatsapp")
                    resolved_contact = details.get("search_query", contact)
                    display_name = details.get("display_name", resolved_contact)
                    app_logger.info(f"[{target}] Navigating to WhatsApp chat with '{display_name}' (search='{resolved_contact}')...")

                    # State-Aware Self-Healing Navigation into Chat
                    chat_ready = self._open_whatsapp_chat(target, resolved_contact, display_name=display_name)
                    if not chat_ready:
                        return f"Failed to locate or open WhatsApp chat for {display_name}."

                    # Verify still in foreground
                    if not self.ensure_foreground_app(target, package):
                        return "Interrupted: WhatsApp lost focus."

                    # Tap message entry composer (prefer live node bounds, fallback coordinates)
                    ui_chat = self.dump_ui(target)
                    entry_node = self.find_node_by_id(ui_chat, "com.whatsapp:id/entry") if ui_chat is not None else None
                    entry_coords = self.get_node_center(entry_node) or (329, 2321)
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", str(entry_coords[0]), str(entry_coords[1])])
                    time.sleep(0.5)

                    # Guard: verify STILL focused before typing
                    if not self.ensure_foreground_app(target, package):
                        return "Interrupted: WhatsApp lost focus."

                    # Type the message
                    message_safe = self._sanitize_adb_text(message)
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "text", message_safe], timeout=15)
                    time.sleep(1.0)

                    # Dismiss soft keyboard so its Return/Next Line key does not intercept Send tap
                    self.hide_keyboard_if_shown(target)
                    time.sleep(0.8)

                    # Verify STILL focused before sending
                    if not self.ensure_foreground_app(target, package):
                        return "Interrupted: WhatsApp lost focus."

                    # Tap Send Button (prefer cached/live node bounds, then Vision OCR fallback, then coords)
                    ui_send = self.dump_ui(target)
                    send_coords = self._locate_ui_coords_with_vision_fallback(
                        target, ui_send,
                        resource_ids=["com.whatsapp:id/send_container", "com.whatsapp:id/send"],
                        text_hints=["send"],
                        default_coords=(988, 2319),
                    )
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", str(send_coords[0]), str(send_coords[1])])
                    time.sleep(1.0)

                    return f"Successfully sent WhatsApp message to {display_name}."
            except Exception as e:
                app_logger.error(f"Failed to send message: {e}")
                return f"Failed to send message: {e}"
            finally:
                if unlocked and kwargs.get("lock_after", True):
                    self._return_home_and_lock(target)

        if intent == "send_file":
            unlocked_file_ui = False
            try:
                contact = (entity or "").strip()
                file_path = kwargs.get("file_path") or ""
                file_query = kwargs.get("file_name") or kwargs.get("file_query") or ""
                if (not file_path or not os.path.isfile(file_path)) and file_query:
                    from backend.services.file_resolver import find_latest_user_file
                    found = find_latest_user_file(file_query)
                    if found:
                        file_path = found["path"]

                if not file_path or not os.path.isfile(file_path):
                    return f"Could not locate requested file '{file_query or file_path}' on this PC."

                fname = os.path.basename(file_path)
                remote_path = f"/sdcard/Download/{fname}"
                push_res = subprocess.run([self.adb_path, "-s", target, "push", file_path, remote_path], capture_output=True, text=True, timeout=20)
                if push_res.returncode != 0:
                    return f"Failed pushing '{fname}' to phone: {push_res.stderr or push_res.stdout}"

                subprocess.run([
                    self.adb_path, "-s", target, "shell", "am", "broadcast",
                    "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE",
                    "-d", f"file://{remote_path}"
                ], capture_output=True, text=True, timeout=8)

                if not contact:
                    return f"Pushed '{fname}' to your phone Download folder (no contact specified)."

                details = self.resolve_contact_details(contact, "whatsapp")
                search_q = details.get("search_query", contact)
                display_name = details.get("display_name", search_q)

                self.unlock_device(target)
                unlocked_file_ui = True
                if not self._open_whatsapp_chat(target, search_q, display_name=display_name):
                    return f"Pushed '{fname}' to your phone, but could not open WhatsApp chat '{display_name}'."

                import time
                time.sleep(0.8)
                ui_chat = self.dump_ui(target)
                attach_btn = self.find_node_by_id(ui_chat, "com.whatsapp:id/input_attach_button") if ui_chat is not None else None
                if attach_btn is None and ui_chat is not None:
                    for n in ui_chat.iter("node"):
                        if (n.get("content-desc") or "").strip().lower() == "attach":
                            attach_btn = n
                            break
                if attach_btn is None:
                    return f"Opened WhatsApp chat '{display_name}' and pushed '{fname}' to /sdcard/Download, please tap Attach -> Document -> {fname}."

                a_coords = self.get_node_center(attach_btn)
                if a_coords:
                    subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", str(a_coords[0]), str(a_coords[1])])
                    time.sleep(1.2)

                # Tap Document icon in attachment sheet
                ui_sheet = self.dump_ui(target)
                doc_node = None
                if ui_sheet is not None:
                    for n in ui_sheet.iter("node"):
                        txt = (n.get("text") or "").strip().lower()
                        desc = (n.get("content-desc") or "").strip().lower()
                        if txt == "document" or desc == "document":
                            doc_node = n
                            break
                if doc_node is not None:
                    dc = self.get_node_center(doc_node)
                    if dc:
                        subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", str(dc[0]), str(dc[1])])
                        time.sleep(1.6)

                # Look for pushed filename inside document picker (or tap Browse documents / Search)
                ui_picker = self.dump_ui(target)
                picked = False
                if ui_picker is not None:
                    for n in ui_picker.iter("node"):
                        nt = (n.get("text") or "").strip()
                        nd = (n.get("content-desc") or "").strip()
                        if fname.lower() in nt.lower() or fname.lower() in nd.lower():
                            pc = self.get_node_center(n)
                            if pc:
                                subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", str(pc[0]), str(pc[1])])
                                picked = True
                                time.sleep(1.5)
                                break

                if picked:
                    ui_confirm = self.dump_ui(target)
                    send_btn = self.find_node_by_id(ui_confirm, "com.whatsapp:id/send") if ui_confirm is not None else None
                    if send_btn is None and ui_confirm is not None:
                        for n in ui_confirm.iter("node"):
                            if (n.get("content-desc") or "").strip().lower() == "send":
                                send_btn = n
                                break
                    if send_btn is not None:
                        sc = self.get_node_center(send_btn)
                        if sc:
                            subprocess.run([self.adb_path, "-s", target, "shell", "input", "tap", str(sc[0]), str(sc[1])])
                            time.sleep(1.0)
                            return f"Successfully sent '{fname}' to {display_name} on WhatsApp."

                return f"Opened WhatsApp chat '{display_name}' and pushed '{fname}' to /sdcard/Download/. Ready to pick & confirm send on phone."
            except Exception as e:
                app_logger.error(f"Failed to send file on WhatsApp: {e}")
                return f"Failed to send file on WhatsApp: {e}"
            finally:
                if unlocked_file_ui and kwargs.get("lock_after", True):
                    self._return_home_and_lock(target)

        if intent == "scan_phone":
            from backend.devices.phone_scanner import scan_phone_context
            try:
                snapshot = scan_phone_context(self.adb_path, target, dump_ui_fn=self.dump_ui)
                merged = snapshot.get("profile_merge", {})
                return (
                    f"Phone scan complete for {target}: found {snapshot.get('contacts_count', 0)} contacts, "
                    f"{snapshot.get('packages_count', 0)} apps, {snapshot.get('files_count', 0)} files, "
                    f"and {len(snapshot.get('whatsapp_chats_visible', []))} visible WhatsApp chats "
                    f"(+{merged.get('added_contacts', 0)} new contacts, +{merged.get('added_chats', 0)} new chats learned)."
                )
            finally:
                if kwargs.get("lock_after", True):
                    self._return_home_and_lock(target)

        if intent == "transfer_file":
            try:
                filename = entity
                import os
                import glob
                user_profile = os.environ.get("USERPROFILE", "C:\\Users\\Jainam")
                search_dirs = [
                    r"D:\ANTIGRAVITY PROJECTS",
                    os.path.join(user_profile, "Desktop"),
                    os.path.join(user_profile, "Downloads"),
                    os.path.join(user_profile, "Documents")
                ]

                found_path = None
                for d in search_dirs:
                    pattern = os.path.join(d, "**", filename)
                    matches = glob.glob(pattern, recursive=True)
                    if matches:
                        found_path = matches[0]
                        break

                if not found_path:
                    from backend.services.file_resolver import find_latest_user_file
                    resolved = find_latest_user_file(filename)
                    if resolved:
                        found_path = resolved["path"]

                if not found_path:
                    return f"Could not find file '{filename}' in Antigravity Projects, Desktop, Downloads, or Documents."

                app_logger.info(f"[{target}] Pushing file {found_path} to device")
                result = subprocess.run([self.adb_path, "-s", target, "push", found_path, "/sdcard/Download/"], capture_output=True, text=True)
                if result.returncode == 0:
                    return f"Successfully transferred {filename} to your phone's Download folder."
                else:
                    return f"Failed to transfer file: {result.stderr}"
            except Exception as e:
                app_logger.error(f"Failed to transfer file: {e}")
                return f"Failed to transfer file: {e}"

        if intent in ["lock_phone", "lock", "lock_mobile", "screen_off"]:
            try:
                subprocess.run([self.adb_path, "-s", target, "shell", "input", "keyevent", "26"])
                return "I have locked your phone screen."
            except Exception as e:
                return f"Failed to lock phone: {e}"

        if intent in ["unlock_phone", "unlock", "wake_phone", "screen_on"]:
            try:
                self.unlock_device(target)
                return "I have unlocked your phone."
            except Exception as e:
                return f"Failed to unlock phone: {e}"

        return f"Unknown intent: {intent}"

    def _get_usb_wlan_ip(self, usb_id: str) -> Optional[str]:
        """Reads the active Wi-Fi IPv4 address from a USB-connected Android device."""
        try:
            res = subprocess.run(
                [self.adb_path, "-s", usb_id, "shell", "ip", "-f", "inet", "addr", "show", "wlan0"],
                capture_output=True, text=True, timeout=4,
            )
            m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)/", res.stdout or "")
            if m and self._is_private_host_ip(m.group(1)):
                return m.group(1)
        except Exception:
            pass
        return None

    def _maybe_arm_usb_async(self, usb_id: str):
        """Arms fixed TCP/IP 5555 & keep-awake settings in the background whenever USB is plugged in."""
        now = time.monotonic()
        last_ts = DeviceManager._armed_usb_timestamps.get(usb_id, -9999.0)
        if usb_id in DeviceManager._arming_usb_serials or (now - last_ts) < 120.0:
            return
        DeviceManager._arming_usb_serials.add(usb_id)

        def _worker():
            try:
                DeviceManager._armed_usb_timestamps[usb_id] = time.monotonic()
                phone_ip = self._get_usb_wlan_ip(usb_id)
                if phone_ip and self._probe_tcp_port(phone_ip, 5555, timeout=0.25):
                    self.connect(f"{phone_ip}:5555")
                    return
                self.arm_wireless_adb(usb_id=usb_id)
            except Exception as e:
                app_logger.debug(f"[Auto-ADB] Background USB arm notice: {e}")
            finally:
                DeviceManager._arming_usb_serials.discard(usb_id)

        threading.Thread(target=_worker, daemon=True, name=f"arm-usb-{usb_id[:8]}").start()

    def arm_wireless_adb(self, usb_id: Optional[str] = None) -> Dict[str, Any]:
        """Configures safe keep-awake ADB settings and arms fixed TCP/IP port 5555 on an attached USB phone."""
        if not usb_id:
            usb_devices = [d for d in self.get_connected_devices(auto_discover=False) if ":" not in d]
            if not usb_devices:
                wireless = [d for d in self.get_connected_devices(auto_discover=True) if ":" in d]
                if wireless:
                    return {"status": "ok", "message": f"Wireless ADB already active on {wireless[0]}.", "device": wireless[0]}
                return {"status": "error", "message": "No USB Android device detected to arm wireless ADB."}
            usb_id = usb_devices[0]

        try:
            # 1. Disable 7-day ADB authorization timeout & prevent Wi-Fi sleep while plugged/awake (official global settings)
            settings_applied = []
            for key, val in (("adb_allowed_connection_time", "0"), ("wifi_sleep_policy", "2")):
                try:
                    s_res = subprocess.run(
                        [self.adb_path, "-s", usb_id, "shell", "settings", "put", "global", key, val],
                        capture_output=True, text=True, timeout=5,
                    )
                    if s_res.returncode == 0:
                        settings_applied.append(f"{key}={val}")
                except Exception:
                    pass

            # 2. Read phone Wi-Fi IP directly over USB
            phone_ip = self._get_usb_wlan_ip(usb_id)

            # 3. Ensure adbd listens on fixed port 5555
            prop_res = subprocess.run(
                [self.adb_path, "-s", usb_id, "shell", "getprop", "service.adb.tcp.port"],
                capture_output=True, text=True, timeout=4,
            )
            already_5555 = (prop_res.stdout or "").strip() == "5555"
            if not already_5555:
                res = subprocess.run([self.adb_path, "-s", usb_id, "tcpip", "5555"], capture_output=True, text=True, timeout=8)
                if res.returncode != 0:
                    return {"status": "error", "message": (res.stderr or res.stdout or "tcpip 5555 failed").strip()}
                time.sleep(1.5)

            # 4. Connect directly to <phone_ip>:5555 (or fall back to mDNS/ARP sweep) and persist in known_devices.json
            wireless_id = None
            if phone_ip:
                candidate = f"{phone_ip}:5555"
                if self.connect(candidate):
                    wireless_id = candidate
            if not wireless_id:
                discovered = self.discover_and_reconnect()
                wireless_id = next((d for d in discovered if ":" in d), None)

            DeviceManager._armed_usb_timestamps[usb_id] = time.monotonic()
            return {
                "status": "ok",
                "usb_device": usb_id,
                "wireless_device": wireless_id,
                "settings_applied": settings_applied,
                "message": (
                    f"Armed ADB port 5555 on {usb_id}"
                    + (f" and linked {wireless_id}." if wireless_id else ".")
                ),
            }
        except Exception as e:
            return {"status": "error", "message": f"Failed to arm wireless ADB: {e}"}

    def capture_phone_screenshot(self) -> Optional[bytes]:
        """Captures PNG screenshot bytes directly from the connected Android phone via ADB."""
        active = self.get_connected_devices()
        if not active:
            return None
        target = active[0]
        try:
            proc = subprocess.run([self.adb_path, "-s", target, "exec-out", "screencap", "-p"], capture_output=True, timeout=10)
            if proc.returncode == 0 and proc.stdout and proc.stdout.startswith(b"\x89PNG"):
                return proc.stdout
        except Exception as e:
            app_logger.warning(f"Phone screencap failed on {target}: {e}")
        return None

    def _locate_ui_coords_with_vision_fallback(
        self,
        target: str,
        ui_root,
        resource_ids: List[str],
        text_hints: List[str],
        default_coords: tuple,
    ) -> tuple:
        """
        Resolves clickable Android UI coordinates safely:
        1) tries known resource-id selectors from UI XML dump,
        2) tries content-desc / text hint match in XML,
        3) falls back to capturing phone screen + Vision/OCR coordinate lookup when app updates break XML IDs,
        4) returns calibrated default_coords as final fallback.
        """
        if ui_root is not None:
            for rid in resource_ids:
                node = self.find_node_by_id(ui_root, rid)
                coords = self.get_node_center(node)
                if coords:
                    return coords
            low_hints = [h.lower() for h in text_hints if h]
            for node in ui_root.iter("node"):
                desc = (node.get("content-desc") or "").strip().lower()
                txt = (node.get("text") or "").strip().lower()
                if any(h == desc or h == txt for h in low_hints):
                    coords = self.get_node_center(node)
                    if coords:
                        return coords

        # Vision / OCR fallback when uiautomator IDs are missing/broken
        try:
            png_bytes = self.capture_phone_screenshot()
            if png_bytes:
                from backend.vision.screen_vision import analyze_screen_question
                import asyncio
                hint_str = ", ".join(text_hints)
                prompt = f"Return ONLY two integers `X Y` pixel coordinates for the '{hint_str}' button on this Android screen, or NONE."
                loop = None
                try:
                    loop = asyncio.get_running_loop()
                except RuntimeError:
                    pass
                if loop is None:
                    res = asyncio.run(analyze_screen_question(prompt, device_type="phone", image_bytes=png_bytes))
                    m = re.search(r"\b(\d{2,4})[\s,x]+(\d{2,4})\b", str(res.get("answer", "")))
                    if m:
                        return int(m.group(1)), int(m.group(2))
        except Exception as ve:
            app_logger.debug(f"[DeviceManager] Vision UI fallback notice: {ve}")

        return default_coords
