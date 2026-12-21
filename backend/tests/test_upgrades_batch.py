import unittest
from unittest.mock import patch

from backend.core.away_mode import is_away_return_command, parse_away_arm_command
from backend.desktop.windows_maintenance import (
    is_brightness_command,
    is_close_app_command,
    is_media_command,
    is_network_status_query,
    is_sleep_command,
    is_time_date_query,
    is_volume_command,
    is_wake_screen_command,
)
from backend.devices.telegram_bot_bridge import (
    TelegramBotBridge,
    _is_laptop_status_query,
    _is_lock_command,
    is_hinglish_query,
)
from backend.island.lyrics_service import attach_romanized_lyrics, devanagari_to_hinglish, has_devanagari
from backend.security.activity_audit import is_laptop_activity_query


class TestUpgradesBatch(unittest.IsolatedAsyncioTestCase):
    def test_hinglish_commands(self):
        self.assertTrue(_is_laptop_status_query("battery kitni hai"))
        self.assertTrue(_is_laptop_status_query("laptop status batao"))
        self.assertTrue(_is_lock_command("laptop lock karo"))
        self.assertTrue(is_volume_command("volume kam karo"))
        self.assertTrue(is_volume_command("awaaz badhao"))
        self.assertTrue(is_brightness_command("brightness 50 karo"))
        self.assertTrue(is_media_command("gaana roko"))
        self.assertTrue(is_media_command("agla gaana"))
        self.assertTrue(is_network_status_query("wifi check karo"))
        self.assertTrue(is_time_date_query("time kya hua"))
        self.assertTrue(is_close_app_command("notepad band karo"))
        self.assertTrue(is_sleep_command("laptop sleep karo"))
        self.assertTrue(is_wake_screen_command("screen jagaao"))
        self.assertTrue(is_laptop_activity_query("kisi ne laptop use kiya kya"))
        self.assertTrue(is_hinglish_query("battery kitni hai"))

        arm = parse_away_arm_command("main 30 min ke liye ja raha hoon laptop ka dhyan rakhna")
        self.assertIsNotNone(arm)
        self.assertEqual(arm["eta_minutes"], 30.0)
        self.assertTrue(is_away_return_command("main wapas aa gaya"))

    def test_devanagari_romanized_lyrics(self):
        sample = "ले जाए मुझे कहाँ (हवाएँ)"
        self.assertTrue(has_devanagari(sample))
        roman = devanagari_to_hinglish(sample)
        self.assertFalse(has_devanagari(roman))
        self.assertIn("le", roman.lower())
        self.assertIn("mujhe", roman.lower())

        enriched = attach_romanized_lyrics({
            "found": True,
            "synced": True,
            "lines": [{"time": 1.0, "text": "हवाएँ"}],
            "plain_lines": [],
        })
        self.assertTrue(enriched["has_devanagari"])
        self.assertEqual(len(enriched["roman_lines"]), 1)
        self.assertFalse(has_devanagari(enriched["roman_lines"][0]["text"]))

        eng = attach_romanized_lyrics({
            "found": True,
            "synced": True,
            "lines": [{"time": 1.0, "text": "I got my red dress on tonight"}],
            "plain_lines": [],
        })
        self.assertFalse(eng["has_devanagari"])
        self.assertEqual(eng["roman_lines"], [])

    async def test_telegram_inline_approval_callback(self):
        called = []

        async def runner(chat_id, text):
            called.append((chat_id, text))
            return "Approved and completed."

        bridge = TelegramBotBridge(bot_token="tok", allowed_chat_id="12345", command_runner=runner)
        # Stranger callback must be rejected
        stranger_ok = await bridge.handle_update({
            "update_id": 1,
            "callback_query": {
                "id": "cb1",
                "data": "approve:latest",
                "message": {"chat": {"id": 99999}, "message_id": 7},
            },
        })
        self.assertFalse(stranger_ok)
        self.assertEqual(bridge.rejected_count, 1)
        self.assertEqual(called, [])

        with patch.object(bridge, "_api_call", return_value={"ok": True}) as mock_api:
            owner_ok = await bridge.handle_update({
                "update_id": 2,
                "callback_query": {
                    "id": "cb2",
                    "data": "approve:latest",
                    "message": {"chat": {"id": 12345}, "message_id": 8},
                },
            })
            self.assertTrue(owner_ok)
            self.assertEqual(called, [("12345", "Yes proceed")])
            methods = [c.args[0] for c in mock_api.call_args_list]
            self.assertIn("answerCallbackQuery", methods)
            self.assertIn("sendMessage", methods)

        aid = bridge._extract_approval_id("Status: awaiting_approval (cfm_abc123). Reply Yes proceed.")
        self.assertEqual(aid, "cfm_abc123")
        btns = bridge.build_approval_buttons(aid)
        self.assertEqual(btns[0][0]["callback_data"], "approve:cfm_abc123")
        self.assertEqual(btns[0][1]["callback_data"], "cancel:cfm_abc123")


if __name__ == "__main__":
    unittest.main()
