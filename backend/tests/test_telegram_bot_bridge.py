import unittest
from unittest.mock import MagicMock, patch

from backend.desktop.windows_maintenance import (
    is_windows_update_query,
    resolve_single_settings_page,
)
from backend.devices.messaging import MessagingHub
from backend.devices.telegram_bot_bridge import (
    TelegramBotBridge,
    _chunk_text,
    _is_laptop_status_query,
)
from backend.planner.core import PlannerCore
from backend.providers.core import AIProviderManager
from backend.providers.schema import GenerationRequest, Message, ProviderType, Role


class TestTelegramBotBridge(unittest.IsolatedAsyncioTestCase):
    async def test_rejects_unauthorized_chat_id(self):
        runner = MagicMock(return_value="should not run")
        bridge = TelegramBotBridge(bot_token="123:FAKE", allowed_chat_id="111", command_runner=runner)
        bridge.send_reply = MagicMock(return_value=True)
        bridge.send_typing = MagicMock()

        ok = await bridge.handle_update({
            "update_id": 10,
            "message": {"chat": {"id": 999}, "text": "lock my laptop"},
        })
        self.assertFalse(ok)
        self.assertEqual(bridge.rejected_count, 1)
        self.assertEqual(bridge.handled_count, 0)
        self.assertEqual(bridge._offset, 11)
        runner.assert_not_called()
        bridge.send_reply.assert_not_called()

    async def test_authorized_battery_and_command_execution(self):
        runner = MagicMock(return_value="Mission NOVA-123 completed: CPU 18%, RAM 60%")
        bridge = TelegramBotBridge(bot_token="123:FAKE", allowed_chat_id="111", command_runner=runner)
        sent = []
        bridge.send_reply = lambda cid, txt: sent.append((cid, txt)) or True
        bridge.send_typing = MagicMock()

        self.assertTrue(_is_laptop_status_query("What's the laptop percentage"))
        self.assertTrue(_is_laptop_status_query("/status"))
        self.assertTrue(_is_laptop_status_query("Check laptop status"))
        self.assertTrue(_is_laptop_status_query("my pc status"))
        self.assertFalse(_is_laptop_status_query("Check my cpu usage"))

        ok1 = await bridge.handle_update({
            "update_id": 20,
            "message": {"chat": {"id": 111}, "text": "What's the laptop percentage"},
        })
        self.assertTrue(ok1)
        self.assertEqual(len(sent), 1)
        self.assertIn("ADA Live Laptop Status", sent[0][1])
        self.assertIn("Battery:", sent[0][1])
        runner.assert_not_called()

        ok2 = await bridge.handle_update({
            "update_id": 21,
            "message": {"chat": {"id": 111}, "text": "Check my cpu usage"},
        })
        self.assertTrue(ok2)
        runner.assert_called_once_with("111", "Check my cpu usage")
        self.assertEqual(sent[1][0], "111")
        self.assertIn("CPU 18%", sent[1][1])
        self.assertEqual(bridge.handled_count, 2)

    async def test_windows_updates_settings_photos_apps_lock_and_confusion_followup(self):
        runner = MagicMock(return_value="should not hit LLM")
        bridge = TelegramBotBridge(bot_token="123:FAKE", allowed_chat_id="111", command_runner=runner)
        sent = []
        photos = []
        bridge.send_reply = lambda cid, txt: sent.append((cid, txt)) or True
        bridge.send_photo = lambda cid, data, caption="", filename="": photos.append((cid, len(data), caption, filename)) or True
        bridge.send_typing = MagicMock()

        self.assertTrue(is_windows_update_query("Open settings and check if there are any updates system updates to be done"))
        self.assertTrue(is_windows_update_query("/updates"))
        self.assertFalse(is_windows_update_query("status update on my mission"))
        self.assertEqual(resolve_single_settings_page("open wifi settings"), ("Wi-Fi Settings", "ms-settings:network-wifi"))
        self.assertIsNone(resolve_single_settings_page("Open settings and check if there are any updates system updates to be done"))

        # 1. Exact user query checks real Windows Updates + opens Settings
        fake_upd = {
            "ok": True,
            "settings_opened": True,
            "summary_text": "Windows Update Check\nOpened: Settings -> Windows Update\nStatus: Up to date (0 pending software updates).",
        }
        with patch("backend.devices.telegram_bot_bridge.check_windows_updates", return_value=fake_upd) as mock_upd:
            await bridge.handle_update({
                "update_id": 30,
                "message": {"chat": {"id": 111}, "text": "Open settings and check if there are any updates system updates to be done"},
            })
        mock_upd.assert_called_once_with(True, True, 35.0)
        self.assertIn("checking", sent[0][1].lower())
        self.assertIn("Up to date (0 pending software updates).", sent[1][1])

        # 2. Confusion follow-up "??" explains previous exchange instead of hitting LLM
        await bridge.handle_update({
            "update_id": 31,
            "message": {"chat": {"id": 111}, "text": "??"},
        })
        self.assertIn("My previous reply was for", sent[2][1])
        self.assertIn("Up to date", sent[2][1])
        runner.assert_not_called()

        # 3. Single-page Settings launch
        with patch("backend.devices.telegram_bot_bridge.open_settings_uri", return_value=True) as mock_open:
            await bridge.handle_update({
                "update_id": 32,
                "message": {"chat": {"id": 111}, "text": "open wifi settings"},
            })
        mock_open.assert_called_once_with("ms-settings:network-wifi")
        self.assertIn("Wi-Fi Settings", sent[3][1])

        # 4. /screenshot and /photo send images
        with patch("backend.devices.telegram_bot_bridge.capture_desktop_screenshot_jpeg", return_value=(b"\xff\xd8fake", {"size": "1920x1080"})):
            await bridge.handle_update({
                "update_id": 33,
                "message": {"chat": {"id": 111}, "text": "/screenshot"},
            })
        self.assertEqual(photos[0][3], "ada_screenshot.jpg")

        with patch("backend.security.tamper_notifier.capture_webcam_snapshot", return_value=(b"\xff\xd8cam", {"size": "640x480", "flash_triggered": True, "ambient_brightness": 15.0, "brightness": 135.0})) as mock_cam:
            await bridge.handle_update({
                "update_id": 34,
                "message": {"chat": {"id": 111}, "text": "/photo"},
            })
        mock_cam.assert_called_once_with(None, True)
        self.assertEqual(photos[1][3], "ada_webcam.jpg")
        self.assertIn("White flash ON", photos[1][2])

        # 5. /apps and /lock
        with patch("backend.devices.telegram_bot_bridge.format_running_apps_text", return_value="Running Apps Snapshot\n- code.exe: 900 MB"):
            await bridge.handle_update({
                "update_id": 35,
                "message": {"chat": {"id": 111}, "text": "/apps"},
            })
        self.assertIn("Running Apps Snapshot", sent[4][1])

        with patch("backend.devices.telegram_bot_bridge.lock_workstation", return_value=(True, "Laptop locked, Boss.")):
            await bridge.handle_update({
                "update_id": 36,
                "message": {"chat": {"id": 111}, "text": "/lock"},
            })
        self.assertEqual(sent[5][1], "Laptop locked, Boss.")
        runner.assert_not_called()

    def test_planner_no_longer_swallows_compound_open_settings_command(self):
        planner = PlannerCore(provider_manager=MagicMock())
        plan = planner._heuristic_plan("Open settings and check if there are any updates system updates to be done")
        self.assertIsNone(plan)

    def test_offline_fallback_filters_unrelated_whatsapp_rules(self):
        from backend.kernel.events import KernelEventBus
        from backend.kernel.pipeline import KernelPipeline

        pipe = KernelPipeline(KernelEventBus())
        ctx = (
            "- Always default to WhatsApp if no platform is mentioned for messaging.\n"
            "- Never attempt to launch mobile apps (Instagram, WhatsApp, Telegram) as Windows desktop processes.\n"
            "- Maintain a natural, warm, human-nuanced tone with proper capitalization and punctuation.\n"
            "- Resolve WhatsApp groups by ASCII search prefix (e.g. 'mca group' -> search 'Mca').\n"
            "- Name: Jainam\n"
            "- Preferred Tone: Concise, proactive\n"
            "- Primary Devices: Windows Laptop\n"
            "- Primary Apps: Telegram, WhatsApp"
        )
        out = pipe._build_offline_chat_fallback("Check laptop status", ctx, None, RuntimeError("429"))
        self.assertNotIn("Always default to WhatsApp", out)
        self.assertNotIn("ASCII search prefix", out)
        self.assertNotIn("- Name: Jainam", out)
        self.assertNotIn("- Preferred Tone:", out)
        self.assertNotIn("- Primary Devices:", out)
        self.assertIn("Local commands still work right now", out)

    def test_all_offline_utility_matchers_and_driver_updates(self):
        from backend.desktop.windows_maintenance import (
            format_windows_update_report,
            is_brightness_command,
            is_close_app_command,
            is_media_command,
            is_network_status_query,
            is_recent_files_query,
            is_time_date_query,
            is_volume_command,
            try_safe_math,
        )

        # Driver / optional update query detection & report formatting
        self.assertTrue(is_windows_update_query("Any driver updates check additional also"))
        self.assertTrue(is_windows_update_query("/drivers"))
        rep = format_windows_update_report({
            "online_scan": True,
            "software_count": 0,
            "driver_count": 1,
            "pending_software": [],
            "pending_drivers": [{"title": "Realtek Audio Driver", "driver_class": "MEDIA", "downloaded": False}],
            "reboot_pending": False,
        })
        self.assertIn("Software updates: Up to date (0 pending).", rep)
        self.assertIn("Driver / optional updates: 1 pending:", rep)
        self.assertIn("Realtek Audio Driver [MEDIA]", rep)

        # Volume, brightness, media, network, files, time, close-app, safe math
        self.assertTrue(is_volume_command("set volume to 40%"))
        self.assertTrue(is_volume_command("mute"))
        self.assertTrue(is_brightness_command("set brightness to 70%"))
        self.assertTrue(is_brightness_command("dim screen"))
        self.assertTrue(is_media_command("next song"))
        self.assertTrue(is_network_status_query("wifi status"))
        self.assertTrue(is_recent_files_query("recent downloads"))
        self.assertTrue(is_time_date_query("what time is it"))
        self.assertTrue(is_close_app_command("close notepad"))
        self.assertFalse(is_close_app_command("close the ticket"))
        self.assertEqual(try_safe_math("what is 15% of 2400"), "15% of 2400 = 360")
        self.assertEqual(try_safe_math("calculate 45 * 18"), "45 * 18 = 810")
        self.assertIsNone(try_safe_math("__import__('os').system('echo hi')"))

    async def test_groq_and_gemini_model_rotation_on_429(self):
        from unittest.mock import AsyncMock
        from types import SimpleNamespace
        from backend.providers.adapters.groq import GroqProvider
        from backend.providers.adapters.gemini import GeminiProvider

        # Groq rotates from 429 primary to live fallback and cools down primary
        g = GroqProvider.__new__(GroqProvider)
        g._model_cooldowns = {}
        seen_groq = []

        async def fake_groq_create(**kwargs):
            seen_groq.append(kwargs["model"])
            if kwargs["model"] == "openai/gpt-oss-120b":
                raise RuntimeError("429 rate_limit_exceeded RPD 100/100")
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="OK_ROTATED"))],
                usage=SimpleNamespace(prompt_tokens=2, completion_tokens=2, total_tokens=4),
            )

        g.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=fake_groq_create)))
        req = GenerationRequest(model="openai/gpt-oss-120b", messages=[Message(role=Role.USER, content="hi")])
        res = await g.generate(req)
        self.assertEqual(res.content, "OK_ROTATED")
        self.assertEqual(res.model_used, "qwen/qwen3.8-27b")
        self.assertEqual(seen_groq, ["openai/gpt-oss-120b", "qwen/qwen3.8-27b"])

        # Second call skips cooled-down primary directly
        seen_groq.clear()
        res2 = await g.generate(req)
        self.assertEqual(res2.model_used, "qwen/qwen3.8-27b")
        self.assertEqual(seen_groq, ["qwen/qwen3.8-27b"])

        # Gemini rotates from 429 primary to gemini-3.5-flash-lite
        gem = GeminiProvider.__new__(GeminiProvider)
        gem._model_cooldowns = {}
        seen_gem = []

        async def fake_gem_gen(model, contents, config):
            seen_gem.append(model)
            if model == "gemini-3.5-flash":
                raise RuntimeError("429 RESOURCE_EXHAUSTED quota")
            return SimpleNamespace(text="GEM_ROTATED", usage_metadata=None)

        gem.client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=AsyncMock(side_effect=fake_gem_gen))))
        req_g = GenerationRequest(model="gemini-3.5-flash", messages=[Message(role=Role.USER, content="hi")])
        res_g = await gem.generate(req_g)
        self.assertEqual(res_g.content, "GEM_ROTATED")
        self.assertEqual(res_g.model_used, "gemini-3.5-flash-lite")
        self.assertEqual(seen_gem, ["gemini-3.5-flash", "gemini-3.5-flash-lite"])

    async def test_install_updates_routing_script_and_uac_handling(self):
        import tempfile
        from pathlib import Path
        from backend.desktop.windows_maintenance import (
            format_update_install_status,
            is_install_updates_command,
            is_update_progress_query,
            start_windows_updates_install,
            write_update_install_script,
        )

        # Intent detection
        self.assertTrue(is_install_updates_command("Start updating all"))
        self.assertTrue(is_install_updates_command("/updateall"))
        self.assertTrue(is_install_updates_command("install all driver updates"))
        self.assertTrue(is_install_updates_command("download and install updates"))
        self.assertFalse(is_install_updates_command("check for updates"))
        self.assertFalse(is_install_updates_command("Any driver updates check additional also"))
        self.assertFalse(is_install_updates_command("update progress"))
        self.assertTrue(is_update_progress_query("/updateprogress"))
        self.assertTrue(is_update_progress_query("update progress"))

        # Generated PowerShell script uses cached-first lookup, per-update try/catch, preserves {0}/{1}, and never auto-reboots
        with tempfile.TemporaryDirectory() as tmpd:
            sp = Path(tmpd) / "upd.ps1"
            st = Path(tmpd) / "status.json"
            lp = Path(tmpd) / "upd.log"
            write_update_install_script(include_drivers=True, script_path=sp, status_path=st, log_path=lp)
            content = sp.read_text(encoding="utf-8-sig")
            self.assertIn("Type='Driver'", content)
            self.assertIn("$searcher.Online = $false", content)
            self.assertIn("pid = $PID", content)
            self.assertIn("Found {0} pending update(s)", content)
            self.assertIn("[{0}/{1}] [{2}] {3}", content)
            self.assertNotIn("Restart-Computer", content)

        # Mocked start_windows_updates_install: busy OS update -> refuses collision honestly
        busy_act = {
            "active_os_install": True,
            "active_procs": ["tiworker.exe", "trustedinstaller.exe"],
            "recent_events": [{"time": "20:27:57", "id": 43, "msg": "Installation Started: 2026-12 Update (KB5143899)"}],
        }
        with patch("backend.desktop.windows_maintenance.get_windows_update_activity", return_value=busy_act), \
             patch("backend.desktop.windows_maintenance.ctypes.windll.shell32.ShellExecuteW") as mock_shell_busy:
            res_busy = start_windows_updates_install(include_drivers=True, launch_elevated=True)
        self.assertFalse(res_busy["ok"])
        self.assertTrue(res_busy["busy"])
        self.assertIn("KB5143899", res_busy["summary_text"])
        mock_shell_busy.assert_not_called()

        # Mocked idle system: UAC allowed launches COM directly WITHOUT double-clicking Settings UI
        idle_act = {"active_os_install": False, "active_procs": [], "recent_events": []}
        fake_ui = {"settings_opened": True, "clicked_button": "Download & install all", "status_note": "Clicked 'Download & install all' inside Windows Update Settings."}
        with patch("backend.desktop.windows_maintenance.get_windows_update_activity", return_value=idle_act), \
             patch("backend.desktop.windows_maintenance._click_windows_update_button", return_value=fake_ui) as mock_ui, \
             patch("backend.desktop.windows_maintenance.ctypes.windll.shell32.ShellExecuteW", return_value=42) as mock_shell:
            res_ok = start_windows_updates_install(include_drivers=True, launch_elevated=True)
        self.assertTrue(res_ok["ok"])
        self.assertTrue(res_ok["uac_launched"])
        self.assertEqual(mock_shell.call_args.args[1], "runas")
        mock_ui.assert_not_called()

        # UAC declined -> falls back cleanly to Settings UI click
        with patch("backend.desktop.windows_maintenance.get_windows_update_activity", return_value=idle_act), \
             patch("backend.desktop.windows_maintenance._click_windows_update_button", return_value=fake_ui) as mock_ui2, \
             patch("backend.desktop.windows_maintenance.ctypes.windll.shell32.ShellExecuteW", return_value=5):
            res_declined = start_windows_updates_install(include_drivers=True, launch_elevated=True)
        self.assertFalse(res_declined["uac_launched"])
        self.assertIn("declined or blocked", res_declined["summary_text"])
        mock_ui2.assert_called_once()

        # Stale exited PID status is reported honestly instead of staying stuck on SEARCHING
        with patch("backend.desktop.windows_maintenance._is_pid_running", return_value=False), \
             patch("backend.desktop.windows_maintenance.get_windows_update_activity", return_value=busy_act):
            stale_txt = format_update_install_status({
                "stage": "searching",
                "message": "Searching...",
                "pid": 999999,
            }, include_os_activity=True)
        self.assertIn("PROCESS EXITED", stale_txt)
        self.assertIn("KB5143899", stale_txt)

        # Formatting final install status
        txt = format_update_install_status({
            "stage": "completed",
            "message": "Finished: 2 succeeded, 0 failed/partial. Restart required: Yes",
            "reboot_required": True,
            "results": [{"title": "Realtek Net Driver", "result": "Succeeded", "code": 2}],
        }, include_os_activity=False)
        self.assertIn("COMPLETED", txt)
        self.assertIn("[Succeeded] Realtek Net Driver", txt)
        self.assertIn("Restart required: Yes", txt)

        # Telegram routes "Start updating all" straight to installer (never hits LLM planner)
        runner = MagicMock(return_value="should not run LLM planner")
        bridge = TelegramBotBridge(bot_token="123:FAKE", allowed_chat_id="111", command_runner=runner)
        sent = []
        bridge.send_reply = lambda cid, txt: sent.append((cid, txt)) or True
        bridge.send_typing = MagicMock()
        with patch("backend.devices.telegram_bot_bridge.start_windows_updates_install", return_value=res_ok) as mock_start:
            await bridge.handle_update({
                "update_id": 50,
                "message": {"chat": {"id": 111}, "text": "Start updating all"},
            })
        mock_start.assert_called_once_with(True, True)
        runner.assert_not_called()
        self.assertIn("Checking Windows Update service", sent[0][1])
        self.assertIn("Launched elevated Windows Update installer", sent[1][1])

    async def test_wake_screen_and_terminal_color_followup(self):
        from backend.desktop.windows_maintenance import is_wake_screen_command

        self.assertTrue(is_wake_screen_command("Wake*"))
        self.assertTrue(is_wake_screen_command("Wake up the screen ada"))
        self.assertTrue(is_wake_screen_command("turn on screen"))
        self.assertFalse(is_wake_screen_command("wake me up at 7am"))

        seen = []
        bridge = TelegramBotBridge(
            bot_token="123:FAKE",
            allowed_chat_id="111",
            command_runner=lambda cid, txt: seen.append(txt) or f"handled:{txt}",
        )
        sent = []
        bridge.send_reply = lambda cid, txt: sent.append((cid, txt)) or True
        bridge.send_typing = MagicMock()

        # 1. Wake up screen hits offline wake_screen (never hits CapabilityRouter failure!)
        with patch("backend.devices.telegram_bot_bridge.wake_screen", return_value=(True, "Display wake signal sent, Boss.")) as mock_wake:
            await bridge.handle_update({"update_id": 60, "message": {"chat": {"id": 111}, "text": "Wake*"}})
            await bridge.handle_update({"update_id": 61, "message": {"chat": {"id": 111}, "text": "Wake up the screen ada"}})
        self.assertEqual(mock_wake.call_count, 2)
        self.assertEqual(seen, [])
        self.assertIn("Display wake signal sent", sent[0][1])

        # 2. Terminal color follow-up across "Yes proceed" preserves terminal_theme topic!
        await bridge.handle_update({"update_id": 62, "message": {"chat": {"id": 111}, "text": "Change the font colour to green in terminal and cmd"}})
        await bridge.handle_update({"update_id": 63, "message": {"chat": {"id": 111}, "text": "Yes proceed"}})
        await bridge.handle_update({"update_id": 64, "message": {"chat": {"id": 111}, "text": "Change to blue"}})
        await bridge.handle_update({"update_id": 65, "message": {"chat": {"id": 111}, "text": "make background black"}})
        self.assertEqual(seen[0], "Change the font colour to green in terminal and cmd")
        self.assertEqual(seen[1], "Yes proceed")
        self.assertEqual(seen[2], "Change the font colour to blue in terminal and cmd")
        self.assertEqual(seen[3], "Change the background colour to black in terminal and cmd")

        # 3. Unrelated command clears topic so "change to blue" won't hijack forever
        await bridge.handle_update({"update_id": 66, "message": {"chat": {"id": 111}, "text": "Check my cpu usage"}})
        await bridge.handle_update({"update_id": 67, "message": {"chat": {"id": 111}, "text": "Change to blue"}})
        self.assertEqual(seen[5], "Change to blue")

    def test_messaging_llm_skip_and_provider_cooldown_fast_fail(self):
        self.assertFalse(MessagingHub._should_use_llm_draft("Supercell", "supercell", "Your Village is being raided by mohit!"))
        self.assertFalse(MessagingHub._should_use_llm_draft("Ayush", "instagram", "shared an instant."))
        self.assertFalse(MessagingHub._should_use_llm_draft("Friend", "instagram", "Sent you a reel"))
        self.assertTrue(MessagingHub._should_use_llm_draft("Devisri", "whatsapp", "Hey are we meeting tomorrow at 5?"))

    async def test_provider_manager_skips_all_cooled_down_providers(self):
        import time

        pm = AIProviderManager()
        mock_p = MagicMock()
        mock_p.provider_type = ProviderType.GROQ
        mock_p.generate = MagicMock(side_effect=AssertionError("should not call cooled-down provider"))
        pm.registry.register_provider(mock_p)
        pm._cooldowns[ProviderType.GROQ] = time.time() + 300

        req = GenerationRequest(messages=[Message(role=Role.USER, content="hi")])
        with self.assertRaises(RuntimeError):
            await pm.generate(req)
        mock_p.generate.assert_not_called()

    def test_chunk_text_splits_long_replies(self):
        big = ("line\n" * 1200).strip()
        chunks = _chunk_text(big, limit=3900)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(c) <= 3900 for c in chunks))


if __name__ == "__main__":
    unittest.main()
