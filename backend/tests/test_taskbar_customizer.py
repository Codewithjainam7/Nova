import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.desktop.taskbar_customizer import DOCK_THEMES, ModernDockManager, TaskbarCustomizer
from backend.routers.taskbar import router as taskbar_router


class _FakeRegistry:
    """In-memory mock for HKCU registry operations so tests never mutate Windows."""

    def __init__(self):
        self.store = {}

    def read(self, path, name):
        key = (path, name)
        if key not in self.store:
            return False, None
        return True, self.store[key]

    def write_dword(self, path, name, value):
        self.store[(path, name)] = int(value)

    def write_binary(self, path, name, raw):
        self.store[(path, name)] = bytes(raw)

    def delete(self, path, name):
        self.store.pop((path, name), None)


class TestTaskbarCustomizer(unittest.TestCase):
    def _make_customizer(self, root: Path, fake_reg: _FakeRegistry) -> TaskbarCustomizer:
        cust = TaskbarCustomizer(
            backup_path=root / "backup.json",
            state_path=root / "state.json",
        )
        cust._read_reg_value = fake_reg.read
        cust._write_reg_dword = fake_reg.write_dword
        cust._write_reg_binary = fake_reg.write_binary
        cust._delete_reg_value = fake_reg.delete
        cust._refresh_taskbar = lambda restart_explorer=False: None
        return cust

    def test_backup_apply_toggle_and_restore_preserves_unset_and_stuckrects(self):
        with tempfile.TemporaryDirectory() as tmpd:
            reg = _FakeRegistry()
            orig_stuck = bytearray(bytes.fromhex("30000000feffffff0300000003000000"))
            reg.write_dword(r"Software\Microsoft\Windows\CurrentVersion\Search", "SearchboxTaskbarMode", 2)
            reg.write_dword(r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced", "TaskbarBadges", 1)
            reg.write_binary(r"Software\Microsoft\Windows\CurrentVersion\Explorer\StuckRects3", "Settings", bytes(orig_stuck))
            # TaskbarAl, ShowTaskViewButton, TaskbarDa intentionally UNSET originally

            cust = self._make_customizer(Path(tmpd), reg)

            # Apply Preset 1 (stealth_glass)
            res = cust.apply_preset("stealth_glass", restart_explorer=False)
            self.assertTrue(res["ok"])
            self.assertTrue(res["backup_created"])
            self.assertEqual(res["status"]["active_preset"], "stealth_glass")
            self.assertEqual(reg.read(r"Software\Microsoft\Windows\CurrentVersion\Search", "SearchboxTaskbarMode"), (True, 1))
            self.assertEqual(reg.read(r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced", "TaskbarAl"), (True, 1))
            self.assertEqual(reg.read(r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced", "ShowTaskViewButton"), (True, 0))
            # Auto-hide untouched (still 0x03)
            self.assertEqual(reg.read(r"Software\Microsoft\Windows\CurrentVersion\Explorer\StuckRects3", "Settings")[1][8], 0x03)

            # Flip auto_hide OFF -> byte 8 becomes 0x02, all other bytes preserved
            tog = cust.set_toggle("auto_hide", 0, restart_explorer=False)
            self.assertTrue(tog["ok"])
            self.assertEqual(tog["status"]["active_preset"], "custom")
            new_stuck = reg.read(r"Software\Microsoft\Windows\CurrentVersion\Explorer\StuckRects3", "Settings")[1]
            self.assertEqual(new_stuck[8], 0x02)
            self.assertEqual(new_stuck[:8], bytes(orig_stuck[:8]))
            self.assertEqual(new_stuck[9:], bytes(orig_stuck[9:]))

            # Invalid preset & invalid toggle rejected cleanly
            with self.assertRaises(ValueError):
                cust.apply_preset("nonexistent")
            with self.assertRaises(ValueError):
                cust.set_toggle("bad_key", 1)
            with self.assertRaises(ValueError):
                cust.set_toggle("search_mode", 99)

            # Restore original deletes previously unset keys and restores StuckRects3 byte 8 back to 0x03
            rest = cust.restore_original(restart_explorer=False)
            self.assertTrue(rest["ok"])
            self.assertIsNone(rest["status"]["active_preset"])
            self.assertEqual(reg.read(r"Software\Microsoft\Windows\CurrentVersion\Search", "SearchboxTaskbarMode"), (True, 2))
            self.assertEqual(reg.read(r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced", "TaskbarAl"), (False, None))
            self.assertEqual(reg.read(r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced", "ShowTaskViewButton"), (False, None))
            self.assertEqual(reg.read(r"Software\Microsoft\Windows\CurrentVersion\Explorer\StuckRects3", "Settings"), (True, bytes(orig_stuck)))

    def test_taskbar_router_auth_and_endpoints(self):
        app = FastAPI()
        app.include_router(taskbar_router)
        client = TestClient(app)

        with patch("backend.routers.taskbar.remote_auth.is_request_authenticated", return_value=False):
            self.assertEqual(client.get("/api/taskbar").status_code, 401)
            self.assertEqual(client.post("/api/taskbar/apply", json={"preset_id": "stealth_glass"}).status_code, 401)

        with tempfile.TemporaryDirectory() as tmpd:
            reg = _FakeRegistry()
            reg.write_dword(r"Software\Microsoft\Windows\CurrentVersion\Search", "SearchboxTaskbarMode", 2)
            cust = self._make_customizer(Path(tmpd), reg)
            with patch("backend.routers.taskbar.remote_auth.is_request_authenticated", return_value=True), \
                 patch("backend.routers.taskbar.taskbar_customizer", cust):
                r_get = client.get("/api/taskbar")
                self.assertEqual(r_get.status_code, 200)
                self.assertEqual(r_get.json()["presets"][0]["id"], "stealth_glass")
                self.assertEqual(r_get.json()["preset_slots_total"], 4)

                r_bad = client.post("/api/taskbar/apply", json={"preset_id": "unknown"})
                self.assertEqual(r_bad.status_code, 400)

                r_ok = client.post("/api/taskbar/apply", json={"preset_id": "stealth_glass"})
                self.assertEqual(r_ok.status_code, 200)
                self.assertEqual(r_ok.json()["applied_preset"], "stealth_glass")

                r_rest = client.post("/api/taskbar/restore")
                self.assertEqual(r_rest.status_code, 200)
                self.assertTrue(r_rest.json()["ok"])

    def test_permission_denied_registry_key_and_modern_dock_all_five_themes(self):
        with tempfile.TemporaryDirectory() as tmpd:
            root = Path(tmpd)
            reg = _FakeRegistry()
            cust = self._make_customizer(root, reg)

            def _deny_widgets(path, name, value):
                if name == "TaskbarDa":
                    raise PermissionError(5, "Access is denied")
                reg.write_dword(path, name, value)

            cust._write_reg_dword = _deny_widgets
            with self.assertRaises(ValueError) as ctx:
                cust.set_toggle("widgets", 0, restart_explorer=False)
            self.assertIn("blocked changing 'widgets'", str(ctx.exception))

            # Modern Floating Dock: 5 screenshot themes
            expected = {"liquid_dock", "segmented_dark", "segmented_light", "dual_island_dark", "dual_island_light"}
            self.assertEqual(set(DOCK_THEMES.keys()), expected)

            vis_calls = []
            dock = ModernDockManager(config_path=root / "dock.json")
            with patch.object(dock, "set_native_taskbar_visible", side_effect=lambda v: vis_calls.append(v) or True):
                st = dock.update_config(enabled=True, theme_id="segmented_light", hide_native_taskbar=True)
                self.assertTrue(st["config"]["enabled"])
                self.assertEqual(st["active_theme"]["id"], "segmented_light")
                self.assertEqual(st["active_theme"]["layout"], "segmented")
                self.assertEqual(st["active_theme"]["mode"], "light")
                self.assertEqual(vis_calls[-1], False)

                with self.assertRaises(ValueError):
                    dock.update_config(theme_id="nope")

                rest = dock.restore_native_taskbar()
                self.assertTrue(rest["ok"])
                self.assertFalse(rest["state"]["config"]["enabled"])
                self.assertEqual(vis_calls[-1], True)

            with self.assertRaises(ValueError):
                dock.perform_action("launch_app", "nonexistent_app")
            with self.assertRaises(ValueError):
                dock.perform_action("bad_action", "")

            # Router /api/dock/* auth + endpoints
            app = FastAPI()
            app.include_router(taskbar_router)
            client = TestClient(app)
            with patch("backend.routers.taskbar.remote_auth.is_request_authenticated", return_value=False):
                self.assertEqual(client.get("/api/dock/state").status_code, 401)
                self.assertEqual(client.post("/api/dock/config", json={"enabled": True}).status_code, 401)

            with patch("backend.routers.taskbar.remote_auth.is_request_authenticated", return_value=True), \
                 patch("backend.routers.taskbar.modern_dock", dock), \
                 patch.object(dock, "set_native_taskbar_visible", return_value=True):
                r_st = client.get("/api/dock/state")
                self.assertEqual(r_st.status_code, 200)
                self.assertEqual(len(r_st.json()["themes"]), 5)
                r_cfg = client.post("/api/dock/config", json={"enabled": True, "theme_id": "dual_island_dark"})
                self.assertEqual(r_cfg.status_code, 200)
                self.assertEqual(r_cfg.json()["state"]["active_theme"]["id"], "dual_island_dark")
                r_bad = client.post("/api/dock/config", json={"theme_id": "invalid"})
                self.assertEqual(r_bad.status_code, 400)
                r_rn = client.post("/api/dock/restore-native")
                self.assertEqual(r_rn.status_code, 200)
                self.assertTrue(r_rn.json()["ok"])


if __name__ == "__main__":
    unittest.main()
