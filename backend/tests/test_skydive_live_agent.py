import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from backend.skydive.live_agent import (
    SkydiveLiveSession,
    _is_stop_phrase,
    _parse_json_action,
    _repair_stt_homophones,
    _resolve_search_from_text,
    _resolve_site_ex,
    _resolve_site_from_text,
    _to_spoken,
    _uia_digest,
)
from backend.voice.stt_router import STTRouter, clean_stt_transcript, detect_audio_format


class TestSkydiveLiveAgent(unittest.IsolatedAsyncioTestCase):
    def test_parse_json_action_and_stop_phrases(self):
        self.assertEqual(_parse_json_action('```json\n{"action": "click_ref", "ref_id": "#4"}\n```'), {"action": "click_ref", "ref_id": "#4"})
        self.assertEqual(_parse_json_action('Here you go: {"action": "done", "summary": "Clicked"}'), {"action": "done", "summary": "Clicked"})
        self.assertIsNone(_parse_json_action("not json at all"))
        self.assertTrue(_is_stop_phrase("stop skydive"))
        self.assertTrue(_is_stop_phrase("skydive band karo"))
        self.assertTrue(_is_stop_phrase("ruk jao!"))
        self.assertFalse(_is_stop_phrase("open brave"))

    def test_uia_digest_format(self):
        d = _uia_digest(
            {"window_title": "Brave", "elements": [{"ref_id": "#1", "role": "Button", "name": "New Tab", "center": [120, 20]}]},
            [{"title": "Brave"}, {"title": "Notepad"}],
        )
        self.assertIn("Foreground Window: Brave", d)
        self.assertIn('#1 [Button] "New Tab" @(120,20)', d)
        self.assertIn("Notepad", d)

    async def test_closed_loop_focus_click_verify_done(self):
        fake_pm = MagicMock()
        fake_pm.generate = AsyncMock(side_effect=[
            MagicMock(content='{"action": "click_ref", "ref_id": "#2", "label": "Download"}'),
            MagicMock(content='{"action": "done", "summary": "Clicked Download button."}'),
        ])
        session = SkydiveLiveSession(provider_manager=fake_pm)

        uia_before = {
            "ok": True,
            "window_title": "Brave",
            "count": 2,
            "elements": [
                {"ref_id": "#1", "role": "Button", "name": "Back", "center": [30, 60], "is_password": False},
                {"ref_id": "#2", "role": "Button", "name": "Download", "center": [400, 300], "is_password": False},
            ],
        }
        uia_after = {
            "ok": True,
            "window_title": "Brave - Downloading",
            "count": 1,
            "elements": [
                {"ref_id": "#1", "role": "Text", "name": "Downloading setup.exe", "center": [400, 300], "is_password": False},
            ],
        }

        with (
            patch("backend.skydive.live_agent.list_visible_windows", return_value=[{"title": "Brave"}]),
            patch("backend.skydive.live_agent.collect_uia_elements", side_effect=[uia_before, uia_after, uia_after]),
            patch("backend.skydive.live_agent.skydive_runner.input_driver.click_xy", return_value="Clicked (400, 300)") as click_mock,
            patch("backend.skydive.live_agent.skydive_runner.execute_gui_command", return_value={"ok": False, "status": "needs_planner"}),
        ):
            res = await session.run_instruction("click the download button in brave", allow_fast_path=False)

        self.assertTrue(res["ok"], res)
        self.assertEqual(res["status"], "completed")
        click_mock.assert_called_once_with(400, 300)
        self.assertIn("Download", res["summary"])

    async def test_risky_button_pauses_for_approval(self):
        fake_pm = MagicMock()
        fake_pm.generate = AsyncMock(return_value=MagicMock(content='{"action": "click_ref", "ref_id": "#1", "label": "Send"}'))
        session = SkydiveLiveSession(provider_manager=fake_pm)
        uia = {
            "ok": True,
            "window_title": "Mail",
            "count": 1,
            "elements": [{"ref_id": "#1", "role": "Button", "name": "Send", "center": [500, 400], "is_password": False}],
        }
        with (
            patch("backend.skydive.live_agent.list_visible_windows", return_value=[{"title": "Mail"}]),
            patch("backend.skydive.live_agent.collect_uia_elements", return_value=uia),
        ):
            res = await session.run_instruction("click the first button", allow_fast_path=False)
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "awaiting_approval")
        self.assertIsNotNone(res.get("needs_confirm"))

    async def test_observe_fast_path_no_screenshots(self):
        session = SkydiveLiveSession(provider_manager=MagicMock())
        with (
            patch("backend.skydive.live_agent.list_visible_windows", return_value=[{"title": "Brave"}]),
            patch("backend.skydive.live_agent.collect_uia_elements", return_value={
                "ok": True, "window_title": "Brave", "count": 42,
                "elements": [{"ref_id": "#1", "role": "Button", "name": "New Tab", "center": [100, 20]}],
            }),
        ):
            res = await session.run_instruction("observe screen")
        self.assertTrue(res["ok"])
        self.assertEqual(res["uia_count"], 42)
        self.assertIn("Brave", res["summary"])

    def test_spoken_summaries_and_site_resolution(self):
        self.assertEqual(_to_spoken("Focused window 'Codewithjainam7 (Jainam Jain) - Brave'. Now seeing 65 live controls."), "Switched to Brave.")
        self.assertEqual(_to_spoken("Opened https://www.youtube.com/ in Brave Browser."), "Opened YouTube.")
        self.assertEqual(_to_spoken("Opened and verified Notepad."), "Opened Notepad.")
        self.assertEqual(_resolve_site_from_text("open new tab in brave and open youtube"), ("YouTube", "https://www.youtube.com/", "brave"))
        self.assertEqual(_resolve_site_from_text("open github.com in brave"), ("github.com", "https://github.com/", "brave"))
        self.assertEqual(
            _resolve_search_from_text("search bbs gta 6 videos in youtube"),
            ("YouTube", "https://www.youtube.com/results?search_query=bbs+gta+6+videos", "brave"),
        )
        self.assertEqual(
            _resolve_search_from_text("search bbs gta 6", active_window="(7917) YouTube - Brave"),
            ("YouTube", "https://www.youtube.com/results?search_query=bbs+gta+6", "brave"),
        )

    def test_homophone_repair_and_in_tab_forms_navigation(self):
        fixed = _repair_stt_homophones("Google Forms in this type.")
        self.assertEqual(fixed, "Google Forms in this tab.")
        self.assertEqual(_repair_stt_homophones("search bds gt6 in u tube"), "search bbs gta 6 in youtube")

        hit = _resolve_site_ex(fixed)
        self.assertEqual(hit, ("Google Forms", "https://forms.new", "", True))
        self.assertEqual(_resolve_site_ex("open forms in this tab"), ("Google Forms", "https://forms.new", "", True))
        self.assertEqual(_resolve_site_ex("open youtube in brave"), ("YouTube", "https://www.youtube.com/", "brave", False))

    def test_stt_router_format_cleanup_and_cooldown(self):
        self.assertEqual(detect_audio_format(b"RIFF\x00\x00\x00\x00WAVEfmt "), ("audio.wav", "audio/wav"))
        self.assertEqual(detect_audio_format(b"\x1a\x45\xdf\xa3xxxx"), ("audio.webm", "audio/webm"))
        self.assertEqual(clean_stt_transcript("EMPTY"), "")
        self.assertEqual(clean_stt_transcript("[music]"), "")
        self.assertEqual(clean_stt_transcript("Open Google Forms in this tab"), "Open Google Forms in this tab")

        router = STTRouter()
        router.mark_cooldown("groq:whisper-large-v3", 60.0)
        self.assertTrue(router.is_cooled_down("groq:whisper-large-v3"))
        self.assertFalse(router.is_cooled_down("groq:whisper-large-v3-turbo"))

    async def test_intent_normalizer_rescues_ambiguous_phrase(self):
        fake_pm = MagicMock()
        fake_pm.generate = AsyncMock(
            return_value=MagicMock(
                content='{"intent":"open_url","url":"https://forms.new","label":"Google Forms","browser":"brave","in_current_tab":true}'
            )
        )
        session = SkydiveLiveSession(provider_manager=fake_pm)
        with patch("backend.skydive.live_agent.skydive_runner._open_url_in_browser", return_value=(True, "Opened https://forms.new in this tab.")) as nav_mock:
            res = await session.run_instruction("put that survey creator right here")
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["spoken_summary"], "Opened Google Forms here.")
        nav_mock.assert_called_once_with("https://forms.new", "brave", in_current_tab=True)

    async def test_navigate_current_tab_in_place(self):
        from backend.skydive.practical_runner import SkydivePracticalRunner

        runner = SkydivePracticalRunner()
        with (
            patch("backend.skydive.windows_control.focus_window_by_title", return_value=(True, "Focused Brave")),
            patch.object(runner.input_driver, "press_combo") as press_mock,
            patch("pyperclip.paste", return_value="old"),
            patch("pyperclip.copy") as copy_mock,
        ):
            ok, msg = runner.navigate_current_tab("https://forms.new", "brave")
        self.assertTrue(ok)
        self.assertIn("in this tab", msg)
        combos = [c.args[0] for c in press_mock.call_args_list]
        self.assertEqual(combos, ["ctrl+l", "ctrl+v", "enter"])
        copy_mock.assert_any_call("https://forms.new")

    async def test_google_forms_gemini_matches_combobox_replaces_template_and_inserts(self):
        session = SkydiveLiveSession(provider_manager=MagicMock())
        modal_open = {
            "ok": True,
            "window_title": "Untitled form - Google Forms - Brave",
            "count": 3,
            "elements": [
                {"ref_id": "#14", "role": "ListItem", "name": "Create a 5-question survey to collect attendee feedback", "center": [1204, 600]},
                {"ref_id": "#19", "role": "Button", "name": "Create", "center": [1279, 782]},
                {"ref_id": "#21", "role": "ComboBox", "name": "Describe the form or quiz you want to create.", "center": [942, 782]},
            ],
        }
        preview_ready = {
            "ok": True,
            "window_title": "Untitled form - Google Forms - Brave",
            "count": 2,
            "elements": [
                {"ref_id": "#10", "role": "Button", "name": "Insert", "center": [1260, 780]},
            ],
        }
        with (
            patch("backend.skydive.live_agent.collect_uia_elements", side_effect=[modal_open, preview_ready]),
            patch("backend.skydive.live_agent.skydive_runner.input_driver.click_xy") as click_mock,
            patch("backend.skydive.live_agent.skydive_runner.input_driver.press_combo") as key_mock,
            patch("backend.skydive.live_agent.skydive_runner.input_driver.type_text") as type_mock,
        ):
            res = await session._try_google_forms_gemini_create("Create a 7-question tech news survey using gemini", modal_open)
        self.assertTrue(res["ok"])
        self.assertEqual(res["spoken_summary"], "Survey created and inserted.")
        # Clicked ComboBox #21 (NOT template ListItem #14!), then Create #19, then Insert #10
        clicked_pts = [c.args for c in click_mock.call_args_list]
        self.assertEqual(clicked_pts, [(942, 782), (1279, 782), (1260, 780)])
        self.assertEqual([c.args[0] for c in key_mock.call_args_list], ["ctrl+a", "backspace"])
        type_mock.assert_called_once()

    async def test_voice_approval_and_cancel_flow(self):
        fake_pm = MagicMock()
        fake_pm.generate = AsyncMock(return_value=MagicMock(content='{"action": "done", "summary": "Published."}'))
        session = SkydiveLiveSession(provider_manager=fake_pm)

        # First call pauses cleanly with clear spoken prompt
        r1 = await session.run_instruction("publish the form")
        self.assertEqual(r1["status"], "awaiting_approval")
        self.assertEqual(r1["spoken_summary"], "Say yes to publish.")
        self.assertIsNotNone(session.pending_confirm)

        # Saying "yes" approves and runs the pending command with approved=True!
        with (
            patch("backend.skydive.live_agent.list_visible_windows", return_value=[]),
            patch("backend.skydive.live_agent.collect_uia_elements", return_value={"ok": True, "window_title": "Forms", "count": 0, "elements": []}),
        ):
            r2 = await session.run_instruction("yes", allow_fast_path=False)
        self.assertTrue(r2["ok"], r2)
        self.assertEqual(r2["status"], "completed")
        self.assertIsNone(session.pending_confirm)

        # Cancel works too
        r3 = await session.run_instruction("publish the form")
        self.assertEqual(r3["status"], "awaiting_approval")
        r4 = await session.run_instruction("cancel")
        self.assertEqual(r4["status"], "cancelled")
        self.assertIsNone(session.pending_confirm)

    async def test_approved_publish_clicks_google_forms_publish_and_modal(self):
        session = SkydiveLiveSession(provider_manager=MagicMock())
        with (
            patch("backend.skydive.live_agent.focus_window_by_title", return_value=(True, "Focused")),
            patch(
                "backend.skydive.live_agent.find_control_by_name",
                side_effect=[
                    {"role": "Button", "name": "Publish", "center": [1789, 140]},
                    {"role": "Button", "name": "Publish", "center": [1050, 620]},
                ],
            ),
            patch("backend.skydive.live_agent.skydive_runner.input_driver.click_xy") as click_mock,
        ):
            r = await session.run_instruction("publish the form", approved=True)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["spoken_summary"], "Form published.")
        self.assertEqual([c.args for c in click_mock.call_args_list], [(1789, 140), (1050, 620)])

    def test_brave_process_matching_when_title_drops_suffix(self):
        from backend.skydive.windows_control import _match_window_record

        wins = [
            {"title": "ADA // Autonomous AI Operating System", "hwnd": 111, "process": "electron.exe", "app": "ADA"},
            {"title": "(7935) SIENNA SPIRO - The End Of The World - YouTube", "hwnd": 1050854, "process": "brave.exe", "app": "Brave"},
            {"title": "notes.txt - Notepad", "hwnd": 222, "process": "notepad.exe", "app": "Notepad"},
        ]
        hit = _match_window_record(wins, "brave window")
        self.assertIsNotNone(hit)
        self.assertEqual(hit["hwnd"], 1050854)
        self.assertEqual(_match_window_record(wins, "brave tab")["hwnd"], 1050854)
        self.assertEqual(_match_window_record(wins, "browser")["hwnd"], 1050854)
        self.assertEqual(_match_window_record(wins, "notepad")["hwnd"], 222)

        # Spoken summary should prefer [Brave] app tag over 'YouTube' tab title
        self.assertEqual(
            _to_spoken("Focused window '(7935) SIENNA SPIRO - YouTube' [Brave]. Now seeing 40 live controls."),
            "Switched to Brave.",
        )

    def test_open_app_verified_focuses_existing_browser_instead_of_spawning(self):
        from backend.skydive.practical_runner import SkydivePracticalRunner

        runner = SkydivePracticalRunner()
        with (
            patch("backend.skydive.windows_control.focus_window_by_title", return_value=(True, "Focused window 'YouTube' [Brave].")) as foc_mock,
            patch("backend.skydive.practical_runner.subprocess.Popen") as popen_mock,
        ):
            ok, msg = runner._open_app_verified("brave")
        self.assertTrue(ok)
        self.assertIn("Focused window", msg)
        foc_mock.assert_called_once_with("brave")
        popen_mock.assert_not_called()

    def test_whatsapp_address_bar_guard(self):
        session = SkydiveLiveSession(provider_manager=MagicMock())
        uia = {
            "window_title": "WhatsApp",
            "elements": [{"ref_id": "#1", "role": "Edit", "name": "Address and search bar", "center": [500, 50], "is_password": False}],
        }
        outcome, msg = session._run_atomic_action(
            {"action": "click_ref", "ref_id": "#1"},
            uia,
            False,
            goal="search vedya in whatsapp",
        )
        self.assertEqual(outcome, "err")
        self.assertIn("Address and search bar", msg)

    def test_device_manager_battery_skips_redundant_connect(self):
        from backend.devices.core import DeviceManager

        dm = DeviceManager.__new__(DeviceManager)
        dm.adb_path = "adb"
        dm.connected_devices = ["192.168.1.50:5555"]
        fake_res = MagicMock(stdout="  level: 84\n", stderr="")
        with (
            patch.object(dm, "get_connected_devices", return_value=["192.168.1.50:5555"]),
            patch.object(dm, "connect") as conn_mock,
            patch("backend.devices.core.subprocess.run", return_value=fake_res),
        ):
            lvl = dm.get_battery_level()
        self.assertEqual(lvl, "84%")
        conn_mock.assert_not_called()

    async def test_generic_alias_matching_and_url_grounding(self):
        from backend.skydive.live_agent import _is_url_grounded
        from backend.skydive.windows_control import _match_window_record

        self.assertEqual(_repair_stt_homophones("Yes, do control + W."), "Yes, do ctrl+W.")
        wins = [
            {"title": "ADA // Autonomous AI Operating System", "hwnd": 111, "process": "electron.exe", "app": "ADA"},
            {"title": "(7938) YouTube - Brave", "hwnd": 1050854, "process": "brave.exe", "app": "Brave"},
        ]
        # Generic alias token matching resolves noisy trailing words to the running app without one-off regexes
        self.assertEqual(_match_window_record(wins, "brave dare")["hwnd"], 1050854)

        # Hallucinated domains MUST be rejected; known sites and explicitly spoken domains pass
        self.assertFalse(_is_url_grounded("https://random-hallucinated.com", "Switch to Brave"))
        self.assertFalse(_is_url_grounded("https://example-word.com", "hello"))
        self.assertTrue(_is_url_grounded("https://forms.new", "open forms"))
        self.assertTrue(_is_url_grounded("https://github.com/openai", "open github.com"))

        # Any ambiguous single word must NEVER call _open_url_in_browser even if LLM invents a .com URL
        fake_pm = MagicMock()
        fake_pm.generate = AsyncMock(return_value=MagicMock(content='{"intent":"open_url","url":"https://anything.com","label":"Anything"}'))
        session = SkydiveLiveSession(provider_manager=fake_pm)
        with patch("backend.skydive.live_agent.skydive_runner._open_url_in_browser") as open_mock:
            res = await session.run_instruction("hello")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "needs_clarification")
        open_mock.assert_not_called()

    async def test_close_tab_approvals_with_control_w_and_internal_period(self):
        session = SkydiveLiveSession(provider_manager=MagicMock())
        session.last_target_window = "Brave"

        # 1. "Close this tab." stages deterministic ctrl+w pending action
        r1 = await session.run_instruction("Close this tab.")
        self.assertEqual(r1["status"], "awaiting_approval")
        self.assertEqual(r1["spoken_summary"], "Say yes to close this tab.")
        self.assertEqual(session.pending_confirm["action"]["combo"], "ctrl+w")

        # 2. "Yes, do control + W." approves and executes ctrl+w ONLY after verifying Brave is foreground
        with (
            patch("backend.skydive.live_agent.focus_window_by_title", return_value=(True, "Focused [Brave].")) as foc_mock,
            patch("backend.skydive.live_agent.is_foreground_process", return_value=True),
            patch("backend.skydive.live_agent.skydive_runner.input_driver.press_combo", return_value="Pressed ctrl+w") as press_mock,
        ):
            r2 = await session.run_instruction("Yes, do control + W.")
        self.assertTrue(r2["ok"], r2)
        self.assertEqual(r2["spoken_summary"], "Tab closed.")
        foc_mock.assert_called_once_with("Brave")
        press_mock.assert_called_once_with("ctrl+w")

        # 3. "Yes. Do it." (internal period!) ALSO works cleanly
        r3 = await session.run_instruction("Close this tab.")
        self.assertEqual(r3["status"], "awaiting_approval")
        with (
            patch("backend.skydive.live_agent.focus_window_by_title", return_value=(True, "Focused [Brave].")),
            patch("backend.skydive.live_agent.is_foreground_process", return_value=True),
            patch("backend.skydive.live_agent.skydive_runner.input_driver.press_combo", return_value="Pressed ctrl+w") as press_mock2,
        ):
            r4 = await session.run_instruction("Yes. Do it.")
        self.assertTrue(r4["ok"], r4)
        self.assertEqual(r4["spoken_summary"], "Tab closed.")
        press_mock2.assert_called_once_with("ctrl+w")

    async def test_close_tab_refuses_when_target_not_in_front(self):
        session = SkydiveLiveSession(provider_manager=MagicMock())
        session.last_target_window = "Brave"
        await session.run_instruction("Close this tab.")
        with (
            patch("backend.skydive.live_agent.focus_window_by_title", return_value=(True, "Brought forward")),
            patch("backend.skydive.live_agent.is_foreground_process", return_value=False),
            patch("backend.skydive.live_agent.skydive_runner.input_driver.press_combo") as press_mock,
        ):
            res = await session.run_instruction("Yes. Do it.")
        self.assertFalse(res["ok"])
        self.assertIn("nothing was executed", res["summary"])
        press_mock.assert_not_called()

    async def test_intent_normalizer_blocks_hallucinated_bravedare_url(self):
        fake_pm = MagicMock()
        fake_pm.generate = AsyncMock(
            return_value=MagicMock(content='{"intent":"open_url","url":"https://bravedare.com","label":"Brave Dare"}')
        )
        session = SkydiveLiveSession(provider_manager=fake_pm)
        with (
            patch("backend.skydive.live_agent.focus_window_by_title", return_value=(False, "No open window")),
            patch("backend.skydive.live_agent.switch_browser_tab", return_value=(False, "No tab")),
            patch("backend.skydive.live_agent.list_visible_windows", return_value=[]),
            patch("backend.skydive.live_agent.skydive_runner._open_url_in_browser") as open_mock,
        ):
            res = await session.run_instruction("go to brave foo bar")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "needs_clarification")
        open_mock.assert_not_called()

    async def test_extract_and_switch_browser_tab_phrases(self):
        from backend.skydive.live_agent import _extract_tab_switch

        self.assertEqual(_extract_tab_switch("Now can you switch to YouTube tab open in Brave."), ("youtube", "brave"))
        self.assertEqual(_extract_tab_switch("Now can you go to the YouTube tab?"), ("youtube", ""))
        self.assertEqual(_extract_tab_switch("switch to Google Forms survey form tab"), ("google forms survey form", ""))
        self.assertEqual(_extract_tab_switch("in Brave switch to WhatsApp tab"), ("whatsapp", "brave"))
        self.assertIsNone(_extract_tab_switch("Switch to Brave tab."))
        self.assertIsNone(_extract_tab_switch("Switch to Brave window."))
        self.assertIsNone(_extract_tab_switch("open google forms in this tab"))

        session = SkydiveLiveSession(provider_manager=MagicMock())
        with (
            patch("backend.skydive.live_agent.switch_browser_tab", return_value=(True, "Switched to 'YouTube' tab.")) as tab_mock,
            patch("backend.skydive.live_agent.focus_window_by_title") as win_mock,
        ):
            r = await session.run_instruction("Now can you switch to YouTube tab open in Brave.")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["actions"], ["switch_tab:youtube"])
        self.assertEqual(r["spoken_summary"], "Switched to YouTube tab.")
        tab_mock.assert_called_once_with("youtube", "Brave")
        win_mock.assert_not_called()

    async def test_intent_normalizer_switch_window_tries_tab_when_tab_requested(self):
        fake_pm = MagicMock()
        fake_pm.generate = AsyncMock(
            return_value=MagicMock(content='{"intent":"switch_window","title":"Brave"}')
        )
        session = SkydiveLiveSession(provider_manager=fake_pm)
        with (
            patch("backend.skydive.live_agent._extract_tab_switch", return_value=None),
            patch("backend.skydive.live_agent.list_visible_windows", return_value=[{"title": "(1) WhatsApp - Brave", "app": "Brave"}]),
            patch("backend.skydive.live_agent.switch_browser_tab", return_value=(True, "Switched to 'YouTube' tab.")) as tab_mock,
            patch("backend.skydive.live_agent.focus_window_by_title") as win_mock,
        ):
            r = await session.run_instruction("that youtube tab please")
        self.assertTrue(r["ok"], r)
        self.assertTrue(tab_mock.called)
        win_mock.assert_not_called()

    async def test_send_confirmation_asks_direct_or_manual_control(self):
        session = SkydiveLiveSession(provider_manager=MagicMock())
        r = await session.run_instruction("send the form link to vedya on whatsapp")
        self.assertEqual(r["status"], "awaiting_approval")
        self.assertEqual(r["spoken_summary"], "Should I send it directly, or leave it for you to send?")
        self.assertIn("leave it", r["summary"])

        # User choosing manual control clears pending approval cleanly
        r_ctrl = await session.run_instruction("I will send it")
        self.assertEqual(r_ctrl["status"], "cancelled")
        self.assertIsNone(session.pending_confirm)

    async def test_copy_responder_link_clicks_inner_popup_copy(self):
        session = SkydiveLiveSession(provider_manager=MagicMock())
        with (
            patch("backend.skydive.live_agent.focus_window_by_title", return_value=(True, "Focused [Brave].")),
            patch(
                "backend.skydive.live_agent.find_control_by_name",
                side_effect=[
                    {"role": "Button", "name": "Copy responder link", "center": [1660, 139]},
                    {"role": "Button", "name": "Copy", "center": [1120, 410]},
                ],
            ),
            patch("backend.skydive.live_agent.skydive_runner.input_driver.click_xy") as click_mock,
            patch("pyperclip.paste", return_value="https://forms.gle/abc123"),
        ):
            r = await session.run_instruction("copy responder link")
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["clipboard_verified"])
        self.assertEqual(r["spoken_summary"], "Link copied.")
        self.assertEqual([c.args for c in click_mock.call_args_list], [(1660, 139), (1120, 410)])


if __name__ == "__main__":
    unittest.main()
