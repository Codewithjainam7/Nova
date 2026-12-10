import asyncio
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
from fastapi.testclient import TestClient

from backend import main as ada_main
from backend.devices.core import DeviceManager
from backend.devices.phone_scanner import parse_contacts_output
from backend.memory.profile_store import profile_store
from backend.planner.core import PlannerCore
from backend.providers.core import AIProviderManager
from backend.services.file_resolver import find_latest_user_file
from backend.vision.face_identity import FaceIdentityEngine, build_person_greeting


class TestADATrainingAndVision(unittest.IsolatedAsyncioTestCase):
    def test_profile_store_resolves_emoji_group_and_aliases(self):
        mca = profile_store.resolve_entity("mca group", platform="whatsapp")
        self.assertTrue(mca["matched"])
        self.assertEqual(mca["type"], "group")
        self.assertEqual(mca["display_name"], "Mca ❤️🩹🤞🏻🧿")
        self.assertEqual(mca["search_query"], "Mca")

        by_members = profile_store.resolve_entity("the group which has me nandini and devisri", platform="whatsapp")
        self.assertTrue(by_members["matched"])
        self.assertEqual(by_members["search_query"], "Mca")

        manav_wa = profile_store.resolve_entity("manav", platform="whatsapp")
        self.assertEqual(manav_wa["search_query"], "Vedya")

        manav_ig = profile_store.resolve_entity("manav", platform="instagram")
        self.assertEqual(manav_ig["display_name"], "Manav")

        devi = profile_store.resolve_entity("devii", platform="whatsapp")
        self.assertTrue(devi["matched"])
        self.assertEqual(devi["display_name"], "Devisri")

    def test_file_resolver_finds_envirolink_script_in_antigravity_projects(self):
        q = (
            "can u send the envirolink expo script pdf to mca group in whatsapp in mobile "
            "fast its located in envirolink folder in antigravity projects"
        )
        found = find_latest_user_file(q)
        self.assertIsNotNone(found)
        self.assertEqual(found["filename"].lower(), "envirolink-expo-script.pdf")
        self.assertIn("envirolink", found["path"].lower())

    async def test_planner_heuristic_routes_send_file_vision_and_scan_phone(self):
        planner = PlannerCore(AIProviderManager())

        q_send = (
            "can u send the envirolink expo script pdf to mca group in whatsapp in mobile "
            "fast its located in envirolink folder in antigravity projects"
        )
        plan_send = await planner.generate_plan(q_send)
        self.assertEqual(len(plan_send.tasks), 1)
        t = plan_send.tasks[0]
        self.assertIn("device", t.required_tools)
        self.assertEqual(t.action_metadata["intent"], "send_file")
        self.assertEqual(t.action_metadata["entity"], "Mca")
        self.assertEqual(t.action_metadata["display_name"], "Mca ❤️🩹🤞🏻🧿")
        self.assertEqual(t.action_metadata["file_name"].lower(), "envirolink-expo-script.pdf")

        plan_msg = await planner.generate_plan("msg mca group let us meet at 5")
        self.assertEqual(len(plan_msg.tasks), 1)
        tm = plan_msg.tasks[0]
        self.assertEqual(tm.action_metadata["intent"], "send_message")
        self.assertEqual(tm.action_metadata["entity"], "Mca")
        self.assertEqual(tm.action_metadata["display_name"], "Mca ❤️🩹🤞🏻🧿")

        plan_greet = await planner.generate_plan("ADA see who is here and greet my sir")
        self.assertEqual(len(plan_greet.tasks), 1)
        self.assertIn("vision", plan_greet.tasks[0].required_tools)
        self.assertEqual(plan_greet.tasks[0].action_metadata["intent"], "identify_and_greet")

        plan_scan = await planner.generate_plan("scan my phone contacts and apps")
        self.assertEqual(len(plan_scan.tasks), 1)
        self.assertIn("device", plan_scan.tasks[0].required_tools)
        self.assertEqual(plan_scan.tasks[0].action_metadata["intent"], "scan_phone")

    def test_whatsapp_search_excludes_search_input_and_never_types_twice(self):
        dm = DeviceManager()
        search_xml = ET.fromstring("""
        <hierarchy>
          <node resource-id="com.whatsapp:id/search_toolbar" bounds="[0,80][1080,230]">
            <node resource-id="com.whatsapp:id/search_input" text="Mca" bounds="[120,100][920,210]" clickable="true" />
          </node>
          <node resource-id="com.whatsapp:id/contact_row_container" content-desc="Ask Meta AI about Mca" bounds="[0,240][1080,360]">
            <node text="Ask Meta AI" bounds="[180,260][800,320]" />
          </node>
          <node resource-id="com.whatsapp:id/contact_row_container" bounds="[0,380][1080,520]" clickable="true">
            <node resource-id="com.whatsapp:id/conversations_row_contact_name" text="Mca ❤️🩹🤞🏻🧿" bounds="[180,400][780,480]" />
          </node>
        </hierarchy>
        """)

        node = dm._match_whatsapp_result_node(search_xml, search_query="Mca", display_name="Mca ❤️🩹🤞🏻🧿", min_y=220)
        self.assertIsNotNone(node)
        self.assertEqual(node.get("resource-id"), "com.whatsapp:id/conversations_row_contact_name")
        self.assertEqual(dm.get_node_center(node), (480, 440))

        empty_search_xml = ET.fromstring("""
        <hierarchy>
          <node resource-id="com.whatsapp:id/search_input" text="Ask Meta AI or Search" bounds="[120,100][920,210]" clickable="true" />
        </hierarchy>
        """)
        already_typed_xml = ET.fromstring("""
        <hierarchy>
          <node resource-id="com.whatsapp:id/search_input" text="Mca" bounds="[120,100][920,210]" clickable="true" />
        </hierarchy>
        """)
        chat_xml = ET.fromstring("""
        <hierarchy>
          <node resource-id="com.whatsapp:id/conversation_contact_name" text="Mca ❤️🩹🤞🏻🧿" bounds="[150,100][700,190]" />
        </hierarchy>
        """)

        dumps = [empty_search_xml, already_typed_xml, already_typed_xml, search_xml, chat_xml]
        typed_calls = []

        def fake_run(cmd, *args, **kwargs):
            if "text" in cmd:
                typed_calls.append(cmd[-1])
            m = MagicMock()
            m.returncode = 0
            m.stdout = ""
            m.stderr = ""
            return m

        with patch.object(dm, "ensure_foreground_app", return_value=True), \
             patch.object(dm, "hide_keyboard_if_shown"), \
             patch.object(dm, "dump_ui", side_effect=dumps), \
             patch("subprocess.run", side_effect=fake_run), \
             patch("time.sleep"):
            ok = dm._open_whatsapp_chat("192.168.0.103:5555", "Mca", display_name="Mca ❤️🩹🤞🏻🧿", max_attempts=3)

        self.assertTrue(ok)
        self.assertEqual(typed_calls, ["Mca"])

    def test_phone_scanner_contact_parsing(self):
        raw = (
            "Row: 0 display_name=Devisri, data1=+91 99999 11111\n"
            "Row: 1 display_name=Amit Sir, data1=+91 88888 22222\n"
            "Row: 2 display_name=NULL, data1=NULL\n"
        )
        parsed = parse_contacts_output(raw)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0], {"name": "Devisri", "phone": "+91 99999 11111"})
        self.assertEqual(parsed[1], {"name": "Amit Sir", "phone": "+91 88888 22222"})

    def test_face_identity_greetings_and_gallery_lifecycle(self):
        g_owner = build_person_greeting([{"name": "Jainam", "role": "owner", "honorific": "Boss"}], now=datetime(2026, 11, 29, 2, 0))
        self.assertIn("Boss", g_owner)

        g_sir = build_person_greeting(
            [
                {"name": "Jainam", "role": "owner", "honorific": "Boss"},
                {"name": "Amit Sir", "role": "sir", "honorific": "Amit Sir"},
            ],
            now=datetime(2026, 11, 29, 14, 0),
        )
        self.assertIn("Amit Sir", g_sir)
        self.assertIn("Jainam", g_sir)

        g_friends = build_person_greeting(
            [{"name": "Manav", "role": "friend", "honorific": "Manav"}],
            now=datetime(2026, 11, 29, 19, 0),
        )
        self.assertIn("Manav", g_friends)

        g_no_guest = build_person_greeting(
            [
                {"name": "Jainam", "role": "owner", "honorific": "Boss"},
                {"name": "Nandini", "role": "friend", "honorific": "Nandini"},
            ],
            unknown_count=2,
            now=datetime(2026, 11, 29, 23, 58),
        )
        self.assertIn("Nandini", g_no_guest)
        self.assertNotIn("guest", g_no_guest.lower())

        with tempfile.TemporaryDirectory() as td:
            eng = FaceIdentityEngine(gallery_path=Path(td) / "face_gallery.json")
            dummy_img = np.zeros((120, 120, 3), dtype=np.uint8)
            fake_rec = MagicMock()
            v_jainam = np.ones((1, 128), dtype=np.float32)
            v_sir = -np.ones((1, 128), dtype=np.float32)

            with patch.object(eng, "extract_face_features", side_effect=[
                [(np.array([10, 10, 50, 50]), v_jainam)],
                [(np.array([20, 20, 50, 50]), v_sir)],
                [(np.array([10, 10, 50, 50]), v_jainam), (np.array([60, 10, 50, 50]), v_sir)],
            ]):
                eng._recognizer = fake_rec
                fake_rec.match.side_effect = lambda feat, ref, _: 0.92 if np.allclose(feat, ref) else 0.05

                r1 = eng.enroll_person("Jainam", [dummy_img], role="owner", honorific="Boss")
                r2 = eng.enroll_person("Amit Sir", [dummy_img], role="sir", honorific="Amit Sir")
                self.assertEqual(r1["status"], "ok")
                self.assertEqual(r2["status"], "ok")
                self.assertEqual(len(eng.list_enrolled()), 2)

                ident = eng.identify_faces(frame_bgr=dummy_img)
                self.assertEqual(ident["status"], "ok")
                self.assertEqual({p["name"] for p in ident["recognized"]}, {"Jainam", "Amit Sir"})
                self.assertIn("Amit Sir", ident["greeting"])
                self.assertTrue(eng.remove_person("Amit Sir"))
                self.assertEqual(len(eng.list_enrolled()), 1)

    def test_fastapi_endpoints_registered(self):
        import base64
        import cv2
        from backend.vision import face_identity as fi_mod

        client = TestClient(ada_main.app)
        r_faces = client.get("/api/vision/faces")
        self.assertEqual(r_faces.status_code, 200)
        self.assertEqual(r_faces.json()["status"], "ok")

        r_prof = client.get("/api/memory/profile")
        self.assertEqual(r_prof.status_code, 200)
        self.assertIn("mca", r_prof.json()["profile"]["contacts"])

        ok_enc, buf = cv2.imencode(".jpg", np.zeros((32, 32, 3), dtype=np.uint8))
        self.assertTrue(ok_enc)
        b64_img = base64.b64encode(buf.tobytes()).decode("ascii")

        prev_frame = fi_mod.face_identity._latest_frame_bytes
        prev_ts = fi_mod.face_identity._latest_frame_ts
        try:
            r_frame = client.post("/api/vision/camera-frame", json={"image_base64": f"data:image/jpeg;base64,{b64_img}"})
            self.assertEqual(r_frame.status_code, 200)
            self.assertEqual(r_frame.json()["status"], "ok")

            with patch.object(fi_mod.face_identity, "enroll_person", return_value={"status": "ok", "name": "Sir", "samples": 1}) as m_enroll, \
                 patch.object(fi_mod.face_identity, "identify_faces", return_value={"status": "ok", "recognized": [], "unknown_count": 0, "greeting": ""}) as m_ident:
                r_enroll = client.post(
                    "/api/vision/faces/enroll",
                    json={"name": "Sir", "role": "sir", "honorific": "Amit Sir", "images_base64": [b64_img]},
                )
                self.assertEqual(r_enroll.status_code, 200)
                self.assertEqual(r_enroll.json()["status"], "ok")

                r_enroll_json = client.post(
                    "/api/vision/faces/enroll-json",
                    json={"name": "Sir", "role": "sir", "honorific": "Amit Sir", "images_base64": [b64_img]},
                )
                self.assertEqual(r_enroll_json.status_code, 200)
                self.assertEqual(m_enroll.call_count, 2)

                r_ident = client.post("/api/vision/faces/identify")
                self.assertEqual(r_ident.status_code, 200)
                self.assertEqual(r_ident.json()["status"], "ok")
                m_ident.assert_called_once()
        finally:
            fi_mod.face_identity._latest_frame_bytes = prev_frame
            fi_mod.face_identity._latest_frame_ts = prev_ts

    async def test_kernel_who_is_with_me_routes_to_vision_never_web_search(self):
        from backend.kernel.schema import KernelRequest, KernelState
        from backend.vision import face_identity as fi_mod

        fake_result = {
            "status": "ok",
            "recognized": [
                {"key": "jainam", "name": "Jainam", "role": "owner", "honorific": "Boss"},
                {"key": "devisri", "name": "Devisri", "role": "friend", "honorific": "Devisri"},
            ],
            "unknown_count": 0,
            "total_faces": 2,
            "greeting": "Good evening, Boss — and hey Devisri! Great to have you here.",
        }

        if ada_main.kernel.state_manager.current_state != KernelState.IDLE:
            await ada_main.kernel.startup()

        with patch.object(fi_mod.face_identity, "identify_faces", return_value=fake_result), \
             patch("backend.search.web_research.WebResearchEngine.research_and_synthesize", side_effect=AssertionError("Must never hit web search")) as m_search:
            for prompt_q in ("who is with me greet them", "again", "check again", "checkagain"):
                resp = await ada_main.kernel.dispatch(
                    KernelRequest(user_input=prompt_q, conversation_id="test_vis")
                )
                self.assertEqual(m_search.call_count, 0)
                self.assertIn("Boss", resp.content)
                self.assertIn("Devisri", resp.content)

    async def test_capability_router_detect_faces_camera_and_briefing_and_low_light(self):
        import cv2
        from backend.kernel.capability_router import CapabilityRouter
        from backend.planner.schema import Task, RiskLevel
        from backend.proactive.briefing import BriefingEngine
        from backend.vision import face_identity as fi_mod

        # 1. Verify LLM-style {"app": "camera", "intent": "detect_faces"} AND {"desktop_action": None, "tools": ["voice"]}
        router = CapabilityRouter(api_manager=AIProviderManager())
        task = Task(
            task_id="t-cam",
            description="Re-check camera feed for faces",
            required_tools=["vision"],
            risk=RiskLevel.LOW,
            action_metadata={"app": "camera", "intent": "detect_faces", "entity": "", "desktop_action": None},
        )
        with patch.object(
            fi_mod.face_identity,
            "identify_faces",
            return_value={"status": "no_faces", "recognized": [], "unknown_count": 0, "total_faces": 0, "mean_brightness": 21.8},
        ):
            ok = await router.route_task(task)
            self.assertTrue(ok)
            self.assertIn("22/255", task.action_metadata["execution_output"])

        voice_task = Task(
            task_id="t-voice",
            description="Greet detected person(s) via voice",
            required_tools=["voice"],
            risk=RiskLevel.LOW,
            action_metadata={"app": None, "intent": None, "desktop_action": None},
        )
        self.assertTrue(await router.route_task(voice_task))

        # 2. Verify all-black cached frontend frame is ignored cleanly instead of shadowing webcam
        ok_b, blk_buf = cv2.imencode(".jpg", np.zeros((64, 64, 3), dtype=np.uint8))
        self.assertTrue(ok_b)
        eng_cache = FaceIdentityEngine()
        eng_cache.update_live_camera_frame(blk_buf.tobytes())
        with patch("cv2.VideoCapture") as m_vc:
            m_cap = MagicMock()
            m_cap.isOpened.return_value = False
            m_vc.return_value = m_cap
            frm = eng_cache.capture_webcam_frame()
            self.assertIsNone(frm)
            m_vc.assert_called()

        # 3. Verify BriefingEngine boot greeting imports Optional cleanly
        be = BriefingEngine(AIProviderManager())
        boot_txt = await be.generate_boot_briefing(
            observed_people=[{"name": "Jainam", "role": "owner", "honorific": "Boss"}]
        )
        self.assertIn("Boss", boot_txt)

        # 4. Verify low-light face extraction on a dim (mean ~22) synthetic test frame derived from enrolled portrait
        sample_path = Path(r"C:\Users\Jainam\Downloads\Images\jainam.jpeg")
        devi_path = Path(r"C:\Users\Jainam\Downloads\Images\Deviii.png")
        if sample_path.exists():
            orig = cv2.imread(str(sample_path))
            scale = 22.0 / max(float(orig.mean()), 1.0)
            dim = np.clip(orig.astype(np.float32) * scale, 0, 255).astype(np.uint8)
            eng = FaceIdentityEngine()
            feats = eng.extract_face_features(dim)
            self.assertGreaterEqual(len(feats), 1)

        # 5. Verify dual-pass phone-LCD glare + flip + dim room recognition identifies both Jainam and Devisri
        if sample_path.exists() and devi_path.exists():
            img_j = cv2.imread(str(sample_path))
            img_d = cv2.imread(str(devi_path))
            scene = np.full((720, 1280, 3), 18, dtype=np.uint8)
            dim_j = cv2.resize(img_j, (260, 340))
            scene[180:520, 200:460] = np.clip(dim_j.astype(np.float32) * 0.30, 0, 255).astype(np.uint8)
            lcd_d = cv2.resize(img_d, (160, 210))
            b_ch, g_ch, r_ch = cv2.split(lcd_d.astype(np.float32))
            lcd_d = cv2.merge([
                np.clip(b_ch * 1.15 * 0.75 + 55, 0, 255),
                np.clip(g_ch * 1.0 * 0.75 + 55, 0, 255),
                np.clip(r_ch * 0.88 * 0.75 + 55, 0, 255),
            ]).astype(np.uint8)
            lcd_d = cv2.flip(cv2.GaussianBlur(lcd_d, (5, 5), 1.5), 1)
            scene[200:410, 680:840] = lcd_d

            eng_ro = FaceIdentityEngine(gallery_path=fi_mod.face_identity.gallery_path, sync_profile=False)
            res_phone = eng_ro.identify_faces(frame_bgr=scene)
            self.assertEqual(res_phone["status"], "ok")
            names_seen = {p["name"] for p in res_phone["recognized"]}
            self.assertIn("Jainam", names_seen)
            self.assertIn("Devisri", names_seen)

            # 6. Verify bright overexposed phone LCD (overall frame mean > 110) next to Jainam still detects & matches both
            bright_scene = np.full((720, 1280, 3), 95, dtype=np.uint8)
            bright_scene[170:510, 160:420] = cv2.resize(img_j, (260, 340))
            over_d = cv2.resize(np.clip(img_d.astype(np.float32) * 1.40 + 60, 0, 255).astype(np.uint8), (220, 290))
            bright_scene[190:480, 740:960] = over_d
            res_bright = eng_ro.identify_faces(frame_bgr=bright_scene)
            self.assertEqual(res_bright["status"], "ok")
            self.assertEqual({p["name"] for p in res_bright["recognized"]}, {"Jainam", "Devisri"})

            # 7. Verify 4-person group frame (Jainam + Devisri + Nandini + Rajat) identifies all 4 together
            nandini_path = Path(r"C:\Users\Jainam\Downloads\Images\nandini.jpeg")
            rajat_path = Path(r"C:\Users\Jainam\Downloads\Images\rajat.jpeg")
            if nandini_path.exists() and rajat_path.exists():
                grp = np.full((720, 1280, 3), 30, dtype=np.uint8)
                grp[160:480, 60:310] = cv2.resize(img_j, (250, 320))
                grp[180:460, 360:580] = cv2.resize(img_d, (220, 280))
                grp[180:460, 640:860] = cv2.resize(cv2.imread(str(nandini_path)), (220, 280))
                grp[180:460, 920:1140] = cv2.resize(cv2.imread(str(rajat_path)), (220, 280))
                res_grp = eng_ro.identify_faces(frame_bgr=grp)
                self.assertEqual(res_grp["status"], "ok")
                self.assertEqual({p["name"] for p in res_grp["recognized"]}, {"Jainam", "Devisri", "Nandini", "Rajat"})

                # 8. Verify sideways 90-degree image auto-rotates & identifies all subjects
                sideways_scene = cv2.rotate(bright_scene, cv2.ROTATE_90_CLOCKWISE)
                res_side = eng_ro.identify_faces(frame_bgr=sideways_scene)
                self.assertEqual(res_side["status"], "ok")
                self.assertEqual({p["name"] for p in res_side["recognized"]}, {"Jainam", "Devisri"})

            raw_trio_path = Path(
                r"C:\Users\Jainam\.gemini\antigravity\brain\ddf450e6-d59e-4171-ba15-1b0c3963974b\.user_uploaded\media_1795977563323_e6cc8916.jpg"
            )
            if raw_trio_path.exists():
                # 8b. Exact uploaded sideways trio JPEG recovers all three (Devisri, Jainam, Nandini)
                res_raw_trio = eng_ro.identify_faces(image_input=str(raw_trio_path))
                self.assertEqual(res_raw_trio["status"], "ok")
                self.assertEqual(
                    {p["name"] for p in res_raw_trio["recognized"]},
                    {"Jainam", "Devisri", "Nandini"},
                )

                # 9. Glared tiny phone-LCD display of upright trio beside webcam Jainam recognizes all three
                upright_trio = cv2.rotate(cv2.imread(str(raw_trio_path)), cv2.ROTATE_90_COUNTERCLOCKWISE)
                phone_scene = np.full((720, 1280, 3), 24, dtype=np.uint8)
                phone_scene[140:540, 260:580] = cv2.resize(img_j, (320, 400))
                lcd_trio = cv2.resize(upright_trio, (250, 145))
                lcd_trio = np.clip(lcd_trio.astype(np.float32) * 0.72 + 78.0, 0, 255).astype(np.uint8)
                phone_scene[240:385, 700:950] = cv2.GaussianBlur(lcd_trio, (3, 3), 0.7)
                res_lcd_trio = eng_ro.identify_faces(frame_bgr=phone_scene)
                self.assertEqual(res_lcd_trio["status"], "ok")
                self.assertEqual(
                    {p["name"] for p in res_lcd_trio["recognized"]},
                    {"Jainam", "Devisri", "Nandini"},
                )

    def test_filename_based_face_sync_and_rename(self):
        import shutil
        from backend.vision.face_identity import parse_person_filename

        self.assertEqual(
            parse_person_filename("Rajat Sir.jpeg"),
            {"key": "rajat sir", "name": "Rajat Sir", "role": "sir", "honorific": "Rajat Sir"},
        )
        self.assertEqual(
            parse_person_filename("jyotsna maam.jpg"),
            {"key": "jyotsna ma'am", "name": "Jyotsna Ma'am", "role": "sir", "honorific": "Jyotsna Ma'am"},
        )
        self.assertEqual(
            parse_person_filename("Devisri (2).png"),
            {"key": "devisri", "name": "Devisri", "role": "friend", "honorific": "Devisri"},
        )
        for junk in (
            "clean waste 1.png",
            "dashboard-wireframe-1024x640.jpg",
            "WhatsApp Image 2026-11-22 at 11.40.04 PM.jpeg",
            "screencapture-localhost-3001-2026-11-26-23_20_22.png",
            "istockphoto-1226159542-2048x2048.jpg",
            "222343.gif",
        ):
            self.assertIsNone(parse_person_filename(junk), f"Expected junk file rejected: {junk}")

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            watch = td_path / "images"
            watch.mkdir()
            eng = FaceIdentityEngine(
                gallery_path=td_path / "face_gallery.json",
                sync_profile=False,
                watch_dirs=[watch],
            )
            import cv2

            blank = np.full((120, 120, 3), 80, dtype=np.uint8)
            cv2.imwrite(str(watch / "rajat.jpg"), blank)
            cv2.imwrite(str(watch / "screencapture-123.png"), blank)

            v1 = np.zeros((1, 128), dtype=np.float32)
            v1[0, 0] = 1.0
            v2 = np.zeros((1, 128), dtype=np.float32)
            v2[0, 0] = 0.85
            v2[0, 1] = 0.52

            with patch.object(
                eng,
                "extract_face_features",
                side_effect=[
                    [(np.array([10, 10, 60, 60]), v1)],
                    [(np.array([10, 10, 60, 60]), v1)],
                    [(np.array([10, 10, 60, 60]), v2)],
                ],
            ):
                listed = eng.list_enrolled()
                self.assertEqual(len(listed), 1)
                self.assertEqual(listed[0]["honorific"], "Rajat")
                self.assertEqual(listed[0]["role"], "friend")

                # Unchanged cache fast-path consumes zero extra extract_face_features calls
                self.assertEqual(eng.sync_named_image_folder()["status"], "unchanged")

                # Rename rajat.jpg -> Rajat Sir.jpg
                shutil.move(str(watch / "rajat.jpg"), str(watch / "Rajat Sir.jpg"))
                listed_renamed = eng.list_enrolled()
                self.assertEqual(len(listed_renamed), 1)
                self.assertEqual(listed_renamed[0]["key"], "rajat sir")
                self.assertEqual(listed_renamed[0]["honorific"], "Rajat Sir")
                self.assertEqual(listed_renamed[0]["role"], "sir")

                # Adding a second sample photo merges onto Rajat Sir
                cv2.imwrite(str(watch / "Rajat Sir (2).jpg"), blank)
                listed_two = eng.list_enrolled()
                self.assertEqual(len(listed_two), 1)
                self.assertEqual(listed_two[0]["sample_count"], 2)

    def test_hdr_phone_bracket_and_bright_roi_recovery(self):
        import cv2
        from backend.vision import face_identity as fi_mod

        known_dir = Path(r"D:\ANTIGRAVITY PROJECTS\Transfer_To_New_Laptop\NOVA_AI\known_faces")
        jainam_p = known_dir / "Jainam.jpeg"
        mith_p = known_dir / "Mithilesh Sir.jpeg"
        poonam_p = known_dir / "Poonam Ma'am.jpg"
        if not (jainam_p.exists() and mith_p.exists() and poonam_p.exists()):
            self.skipTest("known_faces reference images unavailable")

        eng_ro = FaceIdentityEngine(gallery_path=fi_mod.face_identity.gallery_path, sync_profile=False)
        img_j = cv2.imread(str(jainam_p))
        img_m = cv2.imread(str(mith_p))
        img_p = cv2.imread(str(poonam_p))

        # 1. Compressed bright phone screen (pixels squished in [205..244]) inside dark bedroom
        dark_room = np.full((720, 1280, 3), 18, dtype=np.uint8)
        dark_room[180:520, 160:420] = np.clip(cv2.resize(img_j, (260, 340)).astype(np.float32) * 0.40, 0, 255).astype(np.uint8)
        m_small = cv2.resize(img_m, (190, 240)).astype(np.float32)
        m_squished = np.clip(205.0 + (m_small / 255.0) * 39.0, 0, 255).astype(np.uint8)
        dark_room[190:430, 740:930] = m_squished

        res_roi = eng_ro.identify_faces(frame_bgr=dark_room)
        self.assertEqual(res_roi["status"], "ok")
        self.assertEqual({p["honorific"] for p in res_roi["recognized"]}, {"Boss", "Mithilesh Sir"})

        # 2. Clipped phone screen at auto-exposure (white 244 slab) rescued via low-exposure HDR bracket
        normal_clipped = np.full((720, 1280, 3), 18, dtype=np.uint8)
        normal_clipped[180:520, 160:420] = np.clip(cv2.resize(img_j, (260, 340)).astype(np.float32) * 0.45, 0, 255).astype(np.uint8)
        normal_clipped[180:430, 720:940] = np.full((250, 220, 3), 244, dtype=np.uint8)

        low_exp_bracket = np.full((720, 1280, 3), 6, dtype=np.uint8)
        low_exp_bracket[180:430, 720:940] = np.clip(cv2.resize(img_p, (220, 250)).astype(np.float32) * 0.68, 0, 255).astype(np.uint8)

        def _fake_capture():
            eng_ro._last_capture_brackets = [normal_clipped, low_exp_bracket]
            return normal_clipped

        with patch.object(eng_ro, "capture_webcam_frame", side_effect=_fake_capture):
            res_hdr = eng_ro.identify_faces()
        self.assertEqual(res_hdr["status"], "ok")
        self.assertEqual({p["honorific"] for p in res_hdr["recognized"]}, {"Boss", "Poonam Ma'am"})
        self.assertIn("Poonam Ma'am", res_hdr["greeting"])
        self.assertIn("Jainam", res_hdr["greeting"])

    async def test_live_vision_identify_returns_detections_and_prewarms_tts(self):
        import base64
        import cv2
        from backend.vision.face_identity import face_identity

        sample_path = Path(__file__).resolve().parents[2] / "known_faces" / "Jainam.jpeg"
        self.assertTrue(sample_path.exists(), f"Expected known photo at {sample_path}")
        frame = cv2.imread(str(sample_path))
        self.assertIsNotNone(frame)

        # Direct engine check with allow_rotation=False returns bbox detections and frame_size
        res_direct = face_identity.identify_faces(frame_bgr=frame, allow_rotation=False)
        self.assertEqual(res_direct["status"], "ok")
        self.assertEqual(res_direct["frame_size"], [frame.shape[1], frame.shape[0]])
        self.assertGreaterEqual(len(res_direct["detections"]), 1)
        first_det = res_direct["detections"][0]
        self.assertTrue(first_det["matched"])
        self.assertEqual(len(first_det["bbox"]), 4)
        self.assertEqual(first_det["name"], "Jainam")

        ok, buf = cv2.imencode(".jpg", frame)
        self.assertTrue(ok)
        data_url = "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")

        with patch.object(ada_main, "_ensure_tts_task", return_value=None) as mock_prewarm:
            client = TestClient(ada_main.app)
            resp = client.post(
                "/api/vision/faces/identify",
                json={"image_base64": data_url, "live": True},
            )
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["frame_size"], [frame.shape[1], frame.shape[0]])
        self.assertGreaterEqual(len(payload["detections"]), 1)
        self.assertEqual(payload["recognized"][0]["name"], "Jainam")
        self.assertTrue(any(tok in payload["greeting"] for tok in ("Boss", "Jainam")))
        mock_prewarm.assert_called_once()

        # Verify _prewarm_tts populates _TTS_CACHE and /api/tts serves it immediately
        sample_text = "Boss, welcome back."
        fake_mp3 = b"ID3_FAKE_MP3_STREAM"
        stream_calls = 0

        class _FakeCommunicate:
            def __init__(self, *args, **kwargs):
                ct = kwargs.get("connect_timeout")
                rt = kwargs.get("receive_timeout")
                if ct is not None and not isinstance(ct, int):
                    raise TypeError("connect_timeout must be int")
                if rt is not None and not isinstance(rt, int):
                    raise TypeError("receive_timeout must be int")

            async def stream(self):
                nonlocal stream_calls
                stream_calls += 1
                yield {"type": "audio", "data": fake_mp3}

        ada_main._TTS_CACHE.clear()
        ada_main._TTS_INFLIGHT.clear()
        try:
            with patch("aiohttp.TCPConnector", return_value=MagicMock()), patch(
                "edge_tts.Communicate", _FakeCommunicate
            ):
                await ada_main._prewarm_tts(sample_text, max_wait=2.0)
                self.assertEqual(stream_calls, 1)

                client = TestClient(ada_main.app)
                tts_resp = client.get("/api/tts", params={"text": sample_text})
                self.assertEqual(tts_resp.status_code, 200)
                self.assertEqual(tts_resp.content, fake_mp3)
                self.assertEqual(tts_resp.headers.get("accept-ranges"), "bytes")
                self.assertEqual(tts_resp.headers.get("content-length"), str(len(fake_mp3)))
                self.assertEqual(stream_calls, 1)  # served from RAM cache, zero extra synthesis
        finally:
            ada_main._TTS_CACHE.clear()
            ada_main._TTS_INFLIGHT.clear()

        # Verify warm live webcam handle keep_open + /api/vision/live/stop release
        opened_count = 0
        released_count = 0
        bright_frm = np.full((240, 320, 3), 120, dtype=np.uint8)

        class _FakeCap:
            def __init__(self, *args, **kwargs):
                nonlocal opened_count
                opened_count += 1
                self._open = True

            def isOpened(self):
                return self._open

            def set(self, *args):
                return True

            def get(self, *args):
                return 0.0

            def grab(self):
                return True

            def read(self):
                return (True, bright_frm)

            def release(self):
                nonlocal released_count
                if self._open:
                    self._open = False
                    released_count += 1

        with tempfile.TemporaryDirectory() as tmpd:
            eng = FaceIdentityEngine(gallery_path=Path(tmpd) / "g.json", sync_profile=False, watch_dirs=[])
            with patch("cv2.VideoCapture", _FakeCap):
                f1 = eng.capture_webcam_frame(warmup_frames=2, keep_open=True)
                f2 = eng.capture_webcam_frame(warmup_frames=2, keep_open=True)
            self.assertIsNotNone(f1)
            self.assertIsNotNone(f2)
            self.assertEqual(opened_count, 1)
            self.assertEqual(released_count, 0)
            self.assertTrue(eng.stop_live_webcam())
            self.assertEqual(released_count, 1)

        with patch.object(face_identity, "stop_live_webcam", return_value=True) as mock_stop:
            client = TestClient(ada_main.app)
            stop_resp = client.post("/api/vision/live/stop")
            self.assertEqual(stop_resp.status_code, 200)
            self.assertEqual(stop_resp.json(), {"status": "ok", "released": True})
            mock_stop.assert_called_once()

        # Verify honorifics (Jyotsna Ma'am, Sherlyn Ma'am) and multi-person group greetings
        g_maams = build_person_greeting(
            [
                {"key": "jyotsna ma'am", "name": "Jyotsna Ma'am", "role": "sir", "honorific": "Jyotsna Ma'am"},
                {"key": "sherlyn ma'am", "name": "Sherlyn Ma'am", "role": "sir", "honorific": "Sherlyn Ma'am"},
            ],
            unknown_count=0,
        )
        self.assertIn("Jyotsna Ma'am", g_maams)
        self.assertIn("Sherlyn Ma'am", g_maams)

        g_trio = build_person_greeting(
            [
                {"key": "devisri", "name": "Devisri", "role": "friend", "honorific": "Devisri"},
                {"key": "nandini", "name": "Nandini", "role": "friend", "honorific": "Nandini"},
                {"key": "jainam", "name": "Jainam", "role": "owner", "honorific": "Boss"},
            ],
            unknown_count=0,
        )
        self.assertIn("Boss", g_trio)
        self.assertIn("Devisri", g_trio)
        self.assertIn("Nandini", g_trio)

    def test_device_manager_discovers_hotspot_and_skips_unreachable_known_ip(self):
        from backend.devices.core import DeviceManager

        dm = DeviceManager.__new__(DeviceManager)
        dm.adb_path = "adb.exe"
        dm.devices_file = str(Path(tempfile.gettempdir()) / "test_known_devices_unused.json")
        dm.connected_devices = ["192.168.0.103:5555"]
        dm._save_devices = lambda: None

        fake_ipconfig = (
            "Wireless LAN adapter Wi-Fi:\n"
            "   IPv4 Address. . . . . . . . . . . : 10.126.58.158\n"
            "   Default Gateway . . . . . . . . . : fe80::f8e3:bff:fea3:76c4%8\n"
        )
        fake_arp = (
            "Interface: 10.126.58.158 --- 0x8\n"
            "  10.126.58.31          fa-e3-0b-a3-76-c4     dynamic\n"
            "  192.168.43.1          aa-bb-cc-dd-ee-ff     dynamic\n"
            "  224.0.0.22            01-00-5e-00-00-16     static\n"
        )

        class _FakeProc:
            def __init__(self, stdout=""):
                self.stdout = stdout
                self.returncode = 0

        connect_calls = []

        def _fake_probe(host, port=5555, timeout=0.35):
            return host == "10.126.58.31" and int(port) == 5555

        def _fake_connect(target):
            connect_calls.append(target)
            if target == "10.126.58.31:5555":
                if target in dm.connected_devices:
                    dm.connected_devices.remove(target)
                dm.connected_devices.insert(0, target)
                return True
            return False

        def _fake_run(cmd, *args, **kwargs):
            if cmd[0] == "ipconfig":
                return _FakeProc(fake_ipconfig)
            if cmd[0] == "arp":
                return _FakeProc(fake_arp)
            return _FakeProc("")

        self.assertTrue(DeviceManager._is_private_host_ip("10.126.58.31"))
        self.assertTrue(DeviceManager._is_private_host_ip("192.168.43.1"))
        self.assertFalse(DeviceManager._is_private_host_ip("224.0.0.22"))
        self.assertFalse(DeviceManager._is_private_host_ip("192.168.43.255"))

        with patch.object(dm, "_probe_tcp_port", side_effect=_fake_probe), \
             patch.object(dm, "connect", side_effect=_fake_connect), \
             patch.object(dm, "get_connected_devices", return_value=["10.126.58.31:5555"]), \
             patch("backend.devices.core.subprocess.run", side_effect=_fake_run):
            found = dm.discover_and_reconnect()

        self.assertEqual(found, ["10.126.58.31:5555"])
        # Dead home IP was skipped cleanly without invoking slow adb connect
        self.assertEqual(connect_calls, ["10.126.58.31:5555"])
        self.assertEqual(dm.connected_devices[0], "10.126.58.31:5555")

    def test_device_manager_parses_multiline_ipv6_then_ipv4_gateway(self):
        dm = DeviceManager.__new__(DeviceManager)
        dm.adb_path = "adb.exe"
        dm.devices_file = str(Path(tempfile.gettempdir()) / "test_known_devices_multiline.json")
        dm.connected_devices = []
        dm._save_devices = lambda: None

        # IPv4 hotspot gateway sits on the indented line below IPv6 gateway and is absent from arp -a
        fake_ipconfig = (
            "Wireless LAN adapter Wi-Fi:\n"
            "   IPv4 Address. . . . . . . . . . . : 172.20.10.4\n"
            "   Default Gateway . . . . . . . . . : fe80::1234:56ff:fe78:9abc%8\n"
            "                                       172.20.10.1\n\n"
            "Ethernet adapter Ethernet:\n"
        )
        fake_arp = (
            "Interface: 172.20.10.4 --- 0x8\n"
            "  172.20.10.9           aa-bb-cc-dd-ee-01     dynamic\n"
        )

        class _FakeProc:
            def __init__(self, stdout=""):
                self.stdout = stdout
                self.returncode = 0

        probed_hosts = []

        def _fake_probe(host, port=5555, timeout=0.35):
            probed_hosts.append(host)
            return host == "172.20.10.1" and int(port) == 5555

        def _fake_connect(target):
            return target == "172.20.10.1:5555"

        def _fake_run(cmd, *args, **kwargs):
            if cmd[0] == "ipconfig":
                return _FakeProc(fake_ipconfig)
            if cmd[0] == "arp":
                return _FakeProc(fake_arp)
            return _FakeProc("")

        with patch.object(dm, "_probe_tcp_port", side_effect=_fake_probe), \
             patch.object(dm, "connect", side_effect=_fake_connect), \
             patch.object(dm, "get_connected_devices", return_value=["172.20.10.1:5555"]), \
             patch("backend.devices.core.subprocess.run", side_effect=_fake_run):
            found = dm.discover_and_reconnect()

        self.assertEqual(found, ["172.20.10.1:5555"])
        # Default gateway must be probed before arbitrary ARP neighbors
        self.assertEqual(probed_hosts[0], "172.20.10.1")

    async def test_briefing_timeout_fallback_and_nonblocking_ws_chat(self):
        from fastapi import WebSocketDisconnect
        from backend.proactive.briefing import BriefingEngine

        slow_pm = MagicMock()
        slow_pm.generate = AsyncMock(side_effect=asyncio.TimeoutError())
        engine = BriefingEngine(slow_pm)
        greeting = await engine.generate_boot_briefing()
        self.assertTrue(len(greeting) > 10)
        self.assertIn("Boss", greeting)

        class _FakeWS:
            def __init__(self, query_params, incoming):
                self.query_params = query_params
                self._incoming = list(incoming)
                self.sent = []

            async def accept(self):
                return None

            async def send_json(self, data):
                self.sent.append(data)

            async def receive_text(self):
                if self._incoming:
                    item = self._incoming.pop(0)
                    await asyncio.sleep(item[0])
                    return item[1]
                await asyncio.sleep(0.15)
                raise WebSocketDisconnect()

        async def _slow_greeting(*args, **kwargs):
            await asyncio.sleep(0.08)
            return "Slow hotspot greeting, Boss."

        fake_kernel_resp = MagicMock()
        fake_kernel_resp.content = "Battery is 64%."

        with patch("backend.proactive.briefing.BriefingEngine.generate_boot_briefing", side_effect=_slow_greeting), \
             patch("backend.vision.face_identity.face_identity.list_enrolled", return_value=[]), \
             patch.object(ada_main, "_prewarm_tts", new=AsyncMock(return_value=None)), \
             patch.object(ada_main.chat, "add_message", new=AsyncMock(return_value=None)), \
             patch.object(ada_main.chat, "update_message", new=AsyncMock(return_value=None)), \
             patch.object(ada_main.kernel, "dispatch", new=AsyncMock(return_value=fake_kernel_resp)):
            # 1) greeting=1 must not block immediate chat replies while greeting is still warming up
            ws_main = _FakeWS({"greeting": "1"}, [(0.01, '{"content": "battery"}')])
            await ada_main.websocket_chat(ws_main)
            complete_msgs = [m for m in ws_main.sent if m.get("type") == "message_complete"]
            self.assertEqual(complete_msgs[0]["message"]["content"], "Battery is 64%.")
            self.assertTrue(any(m.get("is_greeting") and m["message"]["content"] == "Slow hotspot greeting, Boss." for m in complete_msgs))

            # 2) greeting=0 skips startup greeting entirely (for dynamic island window)
            ws_island = _FakeWS({"greeting": "0"}, [(0.0, '{"content": "battery"}')])
            await ada_main.websocket_chat(ws_island)
            self.assertFalse(any(m.get("is_greeting") for m in ws_island.sent))

    def test_capture_webcam_rejects_black_frames_and_prefers_msmf_on_windows(self):
        import cv2

        black_frm = np.zeros((240, 320, 3), dtype=np.uint8)
        bright_frm = np.full((240, 320, 3), 90, dtype=np.uint8)
        attempted_flags = []

        class _FakeShutterCap:
            def __init__(self, idx, flag):
                attempted_flags.append(flag)
                self._flag = flag
                self._open = True
                self.set_calls = []

            def isOpened(self):
                return self._open

            def set(self, *args):
                self.set_calls.append(args)
                return True

            def get(self, *args):
                return 0.0

            def read(self):
                # MSMF returns pitch-black frame (0.0); DSHOW fallback yields valid frame
                if self._flag == cv2.CAP_MSMF:
                    return (True, black_frm)
                return (True, bright_frm)

            def release(self):
                self._open = False

        created_caps = []

        def _make_cap(idx, flag):
            c = _FakeShutterCap(idx, flag)
            created_caps.append(c)
            return c

        with tempfile.TemporaryDirectory() as tmpd:
            eng = FaceIdentityEngine(gallery_path=Path(tmpd) / "g.json", sync_profile=False, watch_dirs=[])
            with patch("backend.vision.face_identity.sys.platform", "win32"), \
                 patch("cv2.VideoCapture", side_effect=_make_cap):
                out = eng.capture_webcam_frame(warmup_frames=2, keep_open=False)

        self.assertIsNotNone(out)
        self.assertGreater(float(out.mean()), 50.0)
        self.assertEqual(attempted_flags[0], cv2.CAP_MSMF)
        self.assertIn(cv2.CAP_DSHOW, attempted_flags)
        # Never mutate hardware camera exposure/gain/resolution settings
        self.assertTrue(all(len(c.set_calls) == 0 for c in created_caps))

    async def test_demo_hardening_voice_enroll_dim_guard_and_tunnel_backoff(self):
        from backend.cloud.tunnel import CloudflareTunnelManager
        from backend.vision.face_identity import parse_face_enroll_query

        sir_spec = parse_face_enroll_query("ADA please remember this person as Rajat Sir")
        self.assertEqual(sir_spec["role"], "sir")
        self.assertEqual(sir_spec["honorific"], "Rajat Sir")

        owner_spec = parse_face_enroll_query("remember me as Boss")
        self.assertEqual(owner_spec["role"], "owner")
        self.assertEqual(owner_spec["honorific"], "Boss")

        pm = MagicMock()
        planner = PlannerCore(pm)
        enroll_plan = await planner.generate_plan("remember this person as Devisri")
        self.assertEqual(enroll_plan.tasks[0].action_metadata.get("intent"), "enroll_face")
        self.assertEqual(enroll_plan.tasks[0].action_metadata.get("entity"), "Devisri")

        # Dim-light ambient live guard rejects low borderline noise (<0.44)
        with tempfile.TemporaryDirectory() as tmpd:
            eng = FaceIdentityEngine(gallery_path=Path(tmpd) / "g.json", sync_profile=False, watch_dirs=[])
            vec = np.zeros((1, 128), dtype=np.float32)
            vec[0, 0] = 1.0
            gallery = {
                "devisri": {"name": "Devisri", "role": "friend", "honorific": "Devisri", "embeddings": [vec.flatten().tolist()]},
                "rajat": {"name": "Rajat", "role": "friend", "honorific": "Rajat", "embeddings": [vec.flatten().tolist()]},
            }
            eng._save_gallery({"people": gallery})
            dim_frame = np.full((240, 320, 3), 12, dtype=np.uint8)
            fake_match_weak = {
                "status": "ok",
                "recognized": [],
                "detections": [],
                "unknown_count": 1,
                "total_faces": 1,
                "mean_brightness": 12.0,
                "debug_scores": [{"devisri": 0.37, "rajat": 0.34}],
                "annotated": None,
            }
            seen_thresholds = []

            def _capture_thr(frame, gal, thr):
                seen_thresholds.append(thr)
                return fake_match_weak

            with patch.object(eng, "_match_frame_once", side_effect=_capture_thr):
                res_live_dim = eng.identify_faces(frame_bgr=dim_frame, allow_rotation=False)
            self.assertGreaterEqual(seen_thresholds[0], 0.44)
            self.assertEqual(res_live_dim["recognized"], [])

        # CloudflareTunnel respects ADA_ENABLE_TUNNEL=0 and backs off cleanly on 429
        tm = CloudflareTunnelManager()
        with patch.dict("os.environ", {"ADA_ENABLE_TUNNEL": "0"}):
            self.assertIsNone(tm.start_tunnel(port=8000, force=False))

    async def test_screen_vision_and_winrt_ocr(self):
        import cv2
        import io
        from PIL import Image
        from backend.providers.schema import GenerationResponse, ProviderType
        from backend.vision.analysis import OCRManager
        from backend.vision.screen_vision import analyze_screen_question, parse_screen_query

        self.assertEqual(parse_screen_query("what's on my screen")["source"], "desktop")
        self.assertEqual(parse_screen_query("summarize my phone screen")["source"], "phone")
        self.assertIsNone(parse_screen_query("lock my phone screen"))

        # Render high-contrast test text into PNG bytes and extract via real WinRT/Tesseract OCR
        canvas = np.full((120, 520, 3), 255, dtype=np.uint8)
        cv2.putText(canvas, "ADA VISION CHECK 2026", (18, 76), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2)
        buf = io.BytesIO()
        Image.fromarray(cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB)).save(buf, format="PNG")
        png_bytes = buf.getvalue()

        ocr_res = await OCRManager().extract(png_bytes)
        self.assertIn("2026", ocr_res.full_text)

        mock_pm = MagicMock()
        mock_pm.generate = AsyncMock(
            return_value=GenerationResponse(
                content="Your screen displays ADA VISION CHECK 2026.",
                provider_used=ProviderType.GEMINI,
                model_used="gemini-2.5-flash",
            )
        )
        res = await analyze_screen_question(
            question="what is on my screen",
            source="desktop",
            image_bytes=png_bytes,
            provider_manager=mock_pm,
        )
        self.assertEqual(res["status"], "ok")
        self.assertIn("2026", res["answer"])
        sent_req = mock_pm.generate.call_args[0][0]
        self.assertEqual(sent_req.messages[0].images, [png_bytes])

    async def test_notification_watcher_parsing_dedup_and_messaging_send(self):
        from backend.devices.messaging import MessagingHub
        from backend.devices.notification_watcher import PhoneNotificationWatcher, parse_notifications

        sample_dumpsys = (
            "NotificationRecord(0x01: pkg=com.miui.securitycenter id=1 tag=null key=0|com.miui.securitycenter|1)\n"
            "  android.title=String (Security)\n"
            "  android.text=String (Scanning)\n"
            "NotificationRecord(0x02: pkg=com.whatsapp id=10 tag=null key=0|com.whatsapp|10|null)\n"
            "  android.title=String (Devisri (2 messages))\n"
            "  android.text=String (Hey, are you ready for the demo?)\n"
            "NotificationRecord(0x03: pkg=com.whatsapp id=11 tag=group_summary key=0|com.whatsapp|11)\n"
            "  android.title=String (WhatsApp)\n"
            "  android.text=String (3 messages from 2 chats)\n"
            "NotificationRecord(0x04: pkg=com.whatsapp id=12 tag=null key=0|com.whatsapp|12)\n"
            "  android.title=String (Mca ❤️: Jainam)\n"
            "  android.conversationTitle=String (Mca Group)\n"
            "  android.text=String (Lab starts at 10 AM)\n"
            "NotificationRecord(0x05: pkg=com.google.android.apps.messaging id=13 tag=null key=0|sms|13)\n"
            "  android.title=String (BankAlert)\n"
            "  android.text=String (Your OTP is 492810)\n"
        )
        parsed = parse_notifications(sample_dumpsys)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["platform"], "whatsapp")
        self.assertEqual(parsed[0]["sender"], "Devisri")
        self.assertEqual(parsed[1]["sender"], "Mca Group")

        watcher = PhoneNotificationWatcher()
        # First poll seeds standing notifications; second poll skips duplicates; new record triggers once
        self.assertEqual(watcher.poll_once(dumpsys_raw=sample_dumpsys), [])
        self.assertEqual(watcher.poll_once(dumpsys_raw=sample_dumpsys), [])
        next_dump = sample_dumpsys + (
            "NotificationRecord(0x06: pkg=com.instagram.android id=99 tag=direct key=0|ig|99)\n"
            "  android.title=String (Nandini)\n"
            "  android.text=String (See you in lab!)\n"
        )
        fresh = watcher.poll_once(dumpsys_raw=next_dump)
        self.assertEqual(len(fresh), 1)
        self.assertEqual((fresh[0]["platform"], fresh[0]["sender"]), ("instagram", "Nandini"))
        self.assertEqual(watcher.poll_once(dumpsys_raw=next_dump), [])

        # Verify MessagingHub.send_reply routes cleanly to DeviceManager.execute_action
        hub = MessagingHub()
        inc = await hub.receive_message(sender="Devisri", platform="whatsapp", message="Ready?", suggested_reply="Yes!")
        with patch("backend.devices.core.DeviceManager.execute_action", return_value="Sent cleanly") as mock_exec:
            reply_res = await hub.send_reply(reply_text="Yes, heading out!", message_id=inc.id)
        mock_exec.assert_called_once()
        self.assertEqual(reply_res["dispatch_result"], "Sent cleanly")

        # Verify individual dismiss and clear_all broadcast cleanly
        inc2 = await hub.receive_message(sender="Mohit", platform="instagram", message="Check this!", pkg="com.instagram.android")
        self.assertEqual(inc2.pkg, "com.instagram.android")
        mock_ws = MagicMock()
        mock_ws.broadcast = AsyncMock()
        clear_res = await hub.dismiss_message(clear_all=True, events_manager=mock_ws)
        self.assertEqual(clear_res["status"], "success")
        self.assertIsNone(hub.active_message)
        self.assertEqual(inc2.status, "dismissed")
        mock_ws.broadcast.assert_awaited_once()

        # Verify real MIUI/Android publicNotification lockscreen redaction + symbolic GROUP_SUMMARY + multiline String() + phone dismissal sync
        poco_dump = (
            "NotificationRecord(0x0a: pkg=com.whatsapp id=1 tag=null key=0|wa|1 flags=SHOW_LIGHTS|GROUP_SUMMARY)\n"
            "  flags=SHOW_LIGHTS|GROUP_SUMMARY\n"
            "  android.title=String (WhatsApp)\n"
            "  android.text=String (3 new messages)\n"
            "NotificationRecord(0x0b: pkg=com.whatsapp id=2 tag=chat_jagrat key=0|wa|2)\n"
            "  flags=0\n"
            "  extras={\n"
            "    android.title=String (Jagrat)\n"
            "    android.text=String (~JAGRAT)\n"
            "  }\n"
            "  publicNotification=\n"
            "    android.title=String (WhatsApp)\n"
            "    android.text=String (3 new messages)\n"
            "NotificationRecord(0x0c: pkg=com.instagram.android id=3 tag=direct key=0|ig|3)\n"
            "  flags=SHOW_LIGHTS|AUTO_CANCEL\n"
            "  android.title=String (Jainam Jain [itx.jainam_])\n"
            "  android.text=String (Jai jinendra means basic greetings in our culture\n"
            "Hope you are doing well!)\n"
            "  androidx.core.app.extra.COMPAT_TEMPLATE=String (MessagingStyle)\n"
            "NotificationRecord(0x0d: pkg=com.microsoft.appmanager id=4 tag=null key=0|ms|4)\n"
            "  flags=ONGOING_EVENT|NO_CLEAR|FOREGROUND_SERVICE\n"
            "  android.title=String (Your devices are connected.)\n"
            "  android.text=String (Connected to Jainam.)\n"
        )
        poco_items = parse_notifications(poco_dump)
        self.assertEqual(len(poco_items), 2)
        self.assertEqual((poco_items[0]["sender"], poco_items[0]["message"]), ("Jagrat", "~JAGRAT"))
        self.assertEqual(poco_items[1]["sender"], "Jainam Jain")
        self.assertFalse(poco_items[1]["message"].startswith("String ("))
        self.assertIn("Jai jinendra", poco_items[1]["message"])

        # Phone removal auto-syncs dismissal without touching simulated alerts
        w2 = PhoneNotificationWatcher()
        w2.poll_once(dumpsys_raw=poco_dump, seed_initial=False)
        hub2 = MessagingHub()
        phone_msg = await hub2.receive_message(
            sender=poco_items[0]["sender"],
            platform=poco_items[0]["platform"],
            message=poco_items[0]["message"],
            pkg=poco_items[0]["pkg"],
            source_sig=poco_items[0]["signature"],
        )
        sim_msg = await hub2.receive_message(sender="Sim", platform="whatsapp", message="Test")
        # Now simulate user swiping away Jagrat notification on phone (only empty Notification Manager remains)
        w2.poll_once(dumpsys_raw="Current Notification Manager state:\n", seed_initial=False)
        mock_ws2 = MagicMock()
        mock_ws2.broadcast = AsyncMock()
        dismissed_ids = await hub2.sync_active_signatures(w2.last_active_sigs, events_manager=mock_ws2)
        self.assertEqual(dismissed_ids, [phone_msg.id])
        self.assertEqual(phone_msg.status, "dismissed")
        self.assertEqual(sim_msg.status, "pending")
        mock_ws2.broadcast.assert_awaited_once()
        # force_existing=True re-emits active phone alerts even after _seen tracked them
        w2.poll_once(dumpsys_raw=poco_dump, seed_initial=True)
        self.assertEqual(w2.poll_once(dumpsys_raw=poco_dump), [])
        self.assertEqual(len(w2.poll_once(dumpsys_raw=poco_dump, force_existing=True)), 2)

        # Multi-account Instagram bracketed handles ([itx.jainam_]) must be stripped everywhere
        ig_multi_dump = (
            "NotificationRecord(0x0e: pkg=com.instagram.android id=31 tag=direct key=0|ig|31)\n"
            "  flags=SHOW_LIGHTS|AUTO_CANCEL\n"
            "  android.title=String (soulCutu [itx.jainam_])\n"
            "  android.text=String (Sent you a reel)\n"
            "NotificationRecord(0x0f: pkg=com.instagram.android id=32 tag=direct key=0|ig|32)\n"
            "  flags=SHOW_LIGHTS|AUTO_CANCEL\n"
            "  android.title=String ([itx.jainam_] deviiii♥️)\n"
            "  android.text=String (Hey!)\n"
        )
        ig_multi_items = parse_notifications(ig_multi_dump)
        self.assertEqual([item["sender"] for item in ig_multi_items], ["soulCutu", "deviiii♥️"])

        # Multi-message MessagingStyle dumpsys (android.messages=Bundle[]) preserves all unread lines & skips self replies
        wa_multi_dump = (
            "NotificationRecord(0x1e: pkg=com.whatsapp id=1 tag=iMQuct key=0|com.whatsapp|1|iMQuct)\n"
            "  flags=0\n"
            "  extras={\n"
            "    android.title=String (Devisri ☺️)\n"
            "    android.text=String (Aaj ho jayega pakka)\n"
            "    android.selfDisplayName=String (You)\n"
            "    android.isGroupConversation=Boolean (false)\n"
            "    android.messages=Bundle[] (5)\n"
            "      [0] Bundle[{sender=Devisri ☺️, text=Ratio, time=1796918143000}]\n"
            "      [1] Bundle[{sender=Devisri ☺️, text=Thode vedio baaki hai abhi, time=1796918147000}]\n"
            "      [2] Bundle[{sender=You, text=Checking, time=1796918150000}]\n"
            "      [3] Bundle[{sender=Devisri ☺️, text=30 min ka 🥹, time=1796918153000}]\n"
            "      [4] Bundle[{sender=Devisri ☺️, text=Aaj ho jayega pakka, time=1796918159000}]\n"
            "  }\n"
            "NotificationRecord(0x1f: pkg=com.google.android.gm id=2 tag=inbox key=0|gm|2)\n"
            "  flags=SHOW_LIGHTS|AUTO_CANCEL\n"
            "  extras={\n"
            "    android.title=String (GitHub)\n"
            "    android.text=String (2 new notifications)\n"
            "    android.textLines=CharSequence[] (2)\n"
            "      [0] CI build passed on main\n"
            "      [1] PR #12 approved\n"
            "  }\n"
        )
        multi_items = parse_notifications(wa_multi_dump)
        self.assertEqual(len(multi_items), 2)
        self.assertEqual(
            multi_items[0]["messages"],
            ["Ratio", "Thode vedio baaki hai abhi", "30 min ka 🥹", "Aaj ho jayega pakka"],
        )
        self.assertIn("Ratio\nThode vedio baaki hai abhi", multi_items[0]["message"])
        self.assertEqual(multi_items[1]["messages"], ["CI build passed on main", "PR #12 approved"])

        # Incremental arrivals merge cleanly on the same thread_key and preserve history across sliding windows
        hub_thread = MessagingHub()
        m_first = await hub_thread.receive_message(
            sender=multi_items[0]["sender"],
            platform="whatsapp",
            message="Ratio\nThode vedio baaki hai abhi",
            messages=["Ratio", "Thode vedio baaki hai abhi"],
            thread_key=multi_items[0]["thread_key"],
            source_sig="sig_step_1",
            suggested_reply="Okay!",
        )
        m_second = await hub_thread.receive_message(
            sender=multi_items[0]["sender"],
            platform="whatsapp",
            message="Thode vedio baaki hai abhi\n30 min ka 🥹\nAaj ho jayega pakka\nReady now",
            messages=["Thode vedio baaki hai abhi", "30 min ka 🥹", "Aaj ho jayega pakka", "Ready now"],
            thread_key=multi_items[0]["thread_key"],
            source_sig="sig_step_2",
            suggested_reply="Great!",
        )
        self.assertEqual(m_second.id, m_first.id)
        self.assertEqual(
            m_second.messages,
            ["Ratio", "Thode vedio baaki hai abhi", "30 min ka 🥹", "Aaj ho jayega pakka", "Ready now"],
        )
        dismissed_thread = await hub_thread.sync_active_signatures({"sig_step_2"})
        self.assertEqual(dismissed_thread, [])

    def test_device_manager_multi_account_handle_strip_and_return_home_lock(self):
        dm = DeviceManager()
        target = "192.168.0.104:33429"

        # 1. resolve_contact_details strips multi-account [handle] before Instagram/WhatsApp lookup
        resolved = dm.resolve_contact_details("soulCutu [itx.jainam_]", "instagram")
        self.assertEqual(resolved["search_query"], "soulCutu")

        resolved_leading = dm.resolve_contact_details("[itx.jainam_] deviiii♥️", "instagram")
        self.assertNotIn("itx.jainam_", resolved_leading["search_query"])

        # 2. _return_home_and_lock returns to Home (keyevent 3) and locks screen (keyevent 223)
        with patch("subprocess.run") as mock_sub, patch("time.sleep"):
            mock_sub.return_value = MagicMock(returncode=0, stdout="", stderr="")
            dm.is_locked = MagicMock(side_effect=[False, True])
            dm._return_home_and_lock(target)
            cmds = [c.args[0] for c in mock_sub.call_args_list]
            self.assertTrue(any(cmd[-3:] == ["input", "keyevent", "3"] for cmd in cmds))
            self.assertTrue(any(cmd[-3:] == ["input", "keyevent", "223"] for cmd in cmds))
            self.assertFalse(any(cmd[-3:] == ["input", "keyevent", "26"] for cmd in cmds))

        # Falls back to power keyevent 26 if keyevent 223 leaves screen unlocked
        with patch("subprocess.run") as mock_sub, patch("time.sleep"):
            mock_sub.return_value = MagicMock(returncode=0, stdout="", stderr="")
            dm.is_locked = MagicMock(side_effect=[False, False, True])
            dm._return_home_and_lock(target)
            cmds = [c.args[0] for c in mock_sub.call_args_list]
            self.assertTrue(any(cmd[-3:] == ["input", "keyevent", "223"] for cmd in cmds))
            self.assertTrue(any(cmd[-3:] == ["input", "keyevent", "26"] for cmd in cmds))

        # 3. execute_action("send_message", ...) strips [handle] and calls _return_home_and_lock on completion
        thread_xml = ET.fromstring(
            "<hierarchy>"
            '<node class="android.widget.EditText" resource-id="com.instagram.android:id/row_thread_composer_edittext" '
            'text="Message..." bounds="[120,2100][840,2240]" />'
            '<node class="android.widget.TextView" resource-id="com.instagram.android:id/row_thread_composer_send_button_icon" '
            'content-desc="Send" text="Send" bounds="[880,2100][1040,2240]" />'
            "</hierarchy>"
        )
        with patch("subprocess.run") as mock_sub, patch("time.sleep"):
            mock_sub.return_value = MagicMock(returncode=0, stdout="", stderr="")
            dm.get_connected_devices = MagicMock(return_value=[target])
            dm.connect = MagicMock(return_value=True)
            dm.unlock_device = MagicMock(return_value=True)
            dm.ensure_foreground_app = MagicMock(return_value=True)
            dm._open_instagram_chat = MagicMock(return_value=True)
            dm.dump_ui = MagicMock(return_value=thread_xml)
            dm.hide_keyboard_if_shown = MagicMock()
            dm._return_home_and_lock = MagicMock()

            res = dm.execute_action("send_message", "soulCutu [itx.jainam_]", message="Hi!", app="instagram")
            self.assertIn("Successfully sent Instagram message to soulCutu", res)
            self.assertNotIn("[itx.jainam_]", res)
            dm._open_instagram_chat.assert_called_once()
            passed_contact = dm._open_instagram_chat.call_args.args[1]
            self.assertEqual(passed_contact, "soulCutu")
            dm._return_home_and_lock.assert_called_once_with(target)

        # 4. execute_action("send_message", ...) still calls _return_home_and_lock in finally: even if navigation fails
        with patch("subprocess.run") as mock_sub, patch("time.sleep"):
            mock_sub.return_value = MagicMock(returncode=0, stdout="", stderr="")
            dm.get_connected_devices = MagicMock(return_value=[target])
            dm.connect = MagicMock(return_value=True)
            dm.unlock_device = MagicMock(return_value=True)
            dm.ensure_foreground_app = MagicMock(return_value=False)
            dm._open_instagram_chat = MagicMock(return_value=False)
            dm._return_home_and_lock = MagicMock()

            dm.execute_action("send_message", "soulCutu [itx.jainam_]", message="Hi!", app="instagram")
            dm._return_home_and_lock.assert_called_once_with(target)

        # 5. Read-only intents like getstatus / get_battery do NOT lock the phone
        with patch("subprocess.run") as mock_sub:
            mock_sub.return_value = MagicMock(stdout="level: 85\n", stderr="", returncode=0)
            dm.get_connected_devices = MagicMock(return_value=[target])
            dm.connect = MagicMock(return_value=True)
            dm._return_home_and_lock = MagicMock()
            batt_res = dm.execute_action("get_battery", "battery")
            self.assertIn("85%", batt_res)
            dm._return_home_and_lock.assert_not_called()

    def test_notification_watcher_all_apps_bigtext_and_noise_filtering(self):
        from backend.devices.notification_watcher import PhoneNotificationWatcher, parse_notifications

        dumpsys = (
            "NotificationRecord(0x10: pkg=com.linkedin.android id=21 tag=null key=0|li|21)\n"
            "  flags=0x10\n"
            "  android.title=String (Rohan sent you a connection request)\n"
            "  android.bigText=String (I would love to connect regarding the AI role)\n"
            "NotificationRecord(0x11: pkg=com.microsoft.office.outlook id=22 tag=null key=0|out|22)\n"
            "  android.title=String (Prof. Sharma)\n"
            "  android.text=String (Presentation moved to 10 AM)\n"
            "NotificationRecord(0x12: pkg=com.twitter.android id=23 tag=null key=0|tw|23)\n"
            "  android.title=String (Trending)\n"
            "  android.text=String (Open source LLM release notes)\n"
            "NotificationRecord(0x13: pkg=com.miui.mms id=24 tag=null key=0|miui|24)\n"
            "  android.title=String (+91 98200 11223)\n"
            "  android.text=String (Parcel arrived at gate)\n"
            "NotificationRecord(0x14: pkg=com.google.android.dialer id=25 tag=null key=0|call|25)\n"
            "  flags=0x2\n"
            "  category=call\n"
            "  android.title=String (Incoming call)\n"
            "  android.text=String (Mom)\n"
            "NotificationRecord(0x15: pkg=com.notion.id id=26 tag=null key=0|notion|26)\n"
            "  android.title=String (Sprint Board)\n"
            "  android.text=String (Devisri mentioned you in Task #4)\n"
            "NotificationRecord(0x16: pkg=com.spotify.music id=27 tag=media key=0|sp|27)\n"
            "  flags=0x2\n"
            "  category=transport\n"
            "  android.title=String (Faded)\n"
            "  android.text=String (Alan Walker)\n"
            "NotificationRecord(0x17: pkg=com.android.systemui id=28 tag=null key=0|sys|28)\n"
            "  flags=0x2\n"
            "  android.title=String (Charging this device via USB)\n"
            "  android.text=String (Tap for more options)\n"
            "NotificationRecord(0x18: pkg=com.whatsapp id=29 tag=backup key=0|wa|29)\n"
            "  android.progressMax=100\n"
            "  android.title=String (Chat backup)\n"
            "  android.text=String (Uploading 42%)\n"
        )
        items = parse_notifications(dumpsys)
        platforms = [(i["platform"], i["sender"], i["message"], i["pkg"]) for i in items]
        self.assertEqual(len(items), 6)
        self.assertEqual(platforms[0], ("linkedin", "Rohan sent you a connection request", "I would love to connect regarding the AI role", "com.linkedin.android"))
        self.assertEqual(platforms[1][0], "outlook")
        self.assertEqual(platforms[2][0], "x")
        self.assertEqual(platforms[3][0], "sms")
        self.assertEqual(platforms[4][0], "phone")
        self.assertEqual(platforms[5], ("notion", "Sprint Board", "Devisri mentioned you in Task #4", "com.notion.id"))

        # Legacy strict mode still restricts to MESSAGING_PACKAGES if requested
        strict_items = parse_notifications(dumpsys, include_all_apps=False)
        self.assertTrue(all(i["pkg"] != "com.notion.id" for i in strict_items))

        # Verify _fetch_dumpsys triggers throttled auto_discover=True when offline
        watcher = PhoneNotificationWatcher()
        with patch("backend.devices.core.DeviceManager") as mock_dm_cls:
            mock_dm = mock_dm_cls.return_value
            mock_dm.get_connected_devices.return_value = []
            self.assertEqual(watcher._fetch_dumpsys(), "")
            self.assertEqual(
                [c.kwargs.get("auto_discover") for c in mock_dm.get_connected_devices.call_args_list],
                [False, True],
            )
            # Immediate second call respects cooldown and does not spam auto_discover
            mock_dm.get_connected_devices.reset_mock()
            self.assertEqual(watcher._fetch_dumpsys(), "")
            self.assertEqual(
                [c.kwargs.get("auto_discover") for c in mock_dm.get_connected_devices.call_args_list],
                [False],
            )

    async def test_semantic_memory_embedder_consolidator_and_api_routes(self):
        from backend.memory.chroma_store import ChromaVectorStore
        from backend.memory.consolidator import MemoryConsolidator, MemorySummarizer
        from backend.memory.embedder import feature_hash_embedding
        from backend.memory.schema import MemoryItem, MemoryType

        v_py1 = feature_hash_embedding("python asyncio event loop tutorial")
        v_py2 = feature_hash_embedding("python asyncio coroutines guide")
        v_cake = feature_hash_embedding("chocolate cake baking recipe butter sugar")
        sim_related = ChromaVectorStore._cosine_sim(v_py1, v_py2)
        sim_unrelated = ChromaVectorStore._cosine_sim(v_py1, v_cake)
        self.assertEqual(len(v_py1), 384)
        self.assertGreater(sim_related, sim_unrelated)

        # Verify MemoryConsolidator deduplicates and summarizes conversation batches offline
        items = [
            MemoryItem(memory_type=MemoryType.CONVERSATION_MEMORY, content="Boss prefers dark futuristic HUD.", importance=0.8),
            MemoryItem(memory_type=MemoryType.CONVERSATION_MEMORY, content="Boss prefers dark futuristic HUD.", importance=0.5),
            MemoryItem(memory_type=MemoryType.CONVERSATION_MEMORY, content="Working on ADA Mark VII college demo.", importance=0.7),
            MemoryItem(memory_type=MemoryType.CONVERSATION_MEMORY, content="Connected Poco phone over mobile hotspot.", importance=0.7),
            MemoryItem(memory_type=MemoryType.CONVERSATION_MEMORY, content="Tested Sonia neural voice on hotspot.", importance=0.7),
            MemoryItem(memory_type=MemoryType.CONVERSATION_MEMORY, content="Latest session active right now.", importance=0.9),
            MemoryItem(memory_type=MemoryType.CONVERSATION_MEMORY, content="Current battery check succeeded.", importance=0.9),
        ]
        stored = {it.memory_id: it for it in items}

        class _FakeStore:
            def get_all(self):
                return list(stored.values())

            async def add(self, it):
                stored[it.memory_id] = it

            async def delete(self, mid):
                stored.pop(mid, None)

        fake_embedder = MagicMock()
        fake_embedder.embed = AsyncMock(return_value=v_py1)
        cons = MemoryConsolidator(_FakeStore(), MemorySummarizer(), embedder=fake_embedder)
        summary = await cons.consolidate(min_batch_size=4)
        self.assertEqual(summary["duplicates_removed"], 1)
        self.assertEqual(summary["consolidated_groups"], 1)
        self.assertTrue(any(it.memory_type == MemoryType.SEMANTIC_MEMORY for it in stored.values()))

        # Ensure all new FastAPI endpoints are registered
        route_paths = {getattr(r, "path", None) for r in ada_main.app.routes}
        for ep in (
            "/api/memory/items",
            "/api/memory/consolidate",
            "/api/vision/screen/analyze",
            "/api/devices/arm-wireless",
            "/api/messaging/poll",
            "/api/messaging/watcher/status",
        ):
            self.assertIn(ep, route_paths)

    def test_resolve_physical_camera_skips_link_to_windows_virtual_camera(self):
        from backend.vision.face_identity import _resolve_physical_camera_index

        with patch("backend.vision.face_identity.sys.platform", "win32"):
            with patch(
                "backend.vision.face_identity._enumerate_windows_video_devices",
                return_value=["POCO X6 Neo 5G (Windows Virtual Camera)", "Integrated Camera (04f2:b7b9)"],
            ):
                self.assertEqual(_resolve_physical_camera_index(0), 1)

            with patch(
                "backend.vision.face_identity._enumerate_windows_video_devices",
                return_value=["POCO X6 Neo 5G (Windows Virtual Camera)"],
            ):
                self.assertIsNone(_resolve_physical_camera_index(0))
                with tempfile.TemporaryDirectory() as tmpd:
                    eng = FaceIdentityEngine(gallery_path=Path(tmpd) / "g.json", sync_profile=False, watch_dirs=[])
                    with patch("cv2.VideoCapture") as mock_vc:
                        out = eng.capture_webcam_frame(warmup_frames=1, keep_open=False)
                        self.assertIsNone(out)
                        mock_vc.assert_not_called()

    def test_device_manager_discovers_mdns_wireless_debugging_and_auto_connect_reconnects(self):
        import socket
        from backend.devices.core import DeviceManager
        from backend.devices.auto_connect import ADBListener

        dm = DeviceManager.__new__(DeviceManager)
        dm.adb_path = "adb.exe"
        dm.devices_file = str(Path(tempfile.gettempdir()) / "test_known_devices_mdns.json")
        dm.connected_devices = ["192.168.0.104:35811", "192.168.0.104:5555"]
        dm._save_devices = lambda: None

        fake_mdns = (
            "List of discovered mdns services\n"
            "adb-givgp7sgyp8lhm8p-OP3z6D\t_adb-tls-pairing._tcp\t192.168.0.104:39999\n"
            "adb-givgp7sgyp8lhm8p-OP3z6D\t_adb-tls-connect._tcp\t192.168.0.104:46731\n"
        )

        class _FakeProc:
            def __init__(self, stdout=""):
                self.stdout = stdout
                self.returncode = 0

        def _fake_run(cmd, *args, **kwargs):
            if len(cmd) >= 3 and cmd[1] == "mdns" and cmd[2] == "services":
                return _FakeProc(fake_mdns)
            if len(cmd) >= 3 and cmd[1] == "connect":
                return _FakeProc(f"connected to {cmd[2]}")
            return _FakeProc("")

        with patch.object(dm, "_probe_tcp_port", side_effect=lambda h, p=5555, timeout=0.35: h == "192.168.0.104" and int(p) == 46731), \
             patch.object(dm, "get_connected_devices", return_value=["192.168.0.104:46731"]), \
             patch("backend.devices.core.subprocess.run", side_effect=_fake_run):
            found = dm.discover_and_reconnect()

        self.assertEqual(found, ["192.168.0.104:46731"])
        # Old dynamic TLS port 35811 on same host pruned, fixed 5555 preserved
        self.assertEqual(dm.connected_devices[0], "192.168.0.104:46731")
        self.assertNotIn("192.168.0.104:35811", dm.connected_devices)
        self.assertIn("192.168.0.104:5555", dm.connected_devices)

        # Verify ADBListener reconnects on subsequent port updates rather than locking after first connect
        connected_eps = []
        fake_dm = MagicMock()
        fake_dm.get_connected_devices.return_value = []
        fake_dm.connect.side_effect = lambda ep: (connected_eps.append(ep), True)[1]
        listener = ADBListener(fake_dm)

        class _FakeZC:
            def __init__(self, port):
                self._port = port
            def get_service_info(self, stype, name):
                info = MagicMock()
                info.addresses = [socket.inet_aton("192.168.0.104")]
                info.port = self._port
                return info

        with patch("backend.devices.core.DeviceManager._probe_tcp_port", return_value=True):
            listener.add_service(_FakeZC(46731), "_adb-tls-connect._tcp.local.", "svc1")
            listener.update_service(_FakeZC(48123), "_adb-tls-connect._tcp.local.", "svc1")

        self.assertEqual(connected_eps, ["192.168.0.104:46731", "192.168.0.104:48123"])

        # Verify arm_wireless_adb applies safe global settings, reads wlan0 IP directly, arms 5555, and connects <ip>:5555
        dm_arm = DeviceManager.__new__(DeviceManager)
        dm_arm.adb_path = "adb.exe"
        dm_arm.devices_file = str(Path(tempfile.gettempdir()) / "test_known_devices_arm.json")
        dm_arm.connected_devices = []
        dm_arm._save_devices = lambda: None
        DeviceManager._armed_usb_timestamps.clear()

        arm_cmds = []

        def _fake_arm_run(cmd, *args, **kwargs):
            arm_cmds.append(cmd)
            s = " ".join(cmd)
            if "addr show wlan0" in s:
                return _FakeProc("    inet 192.168.0.104/24 brd 192.168.0.255 scope global dynamic wlan0\n")
            if "getprop service.adb.tcp.port" in s:
                return _FakeProc("\n")
            if "connect 192.168.0.104:5555" in s:
                return _FakeProc("connected to 192.168.0.104:5555\n")
            return _FakeProc("")

        with patch.object(dm_arm, "get_connected_devices", return_value=["givgp7sgyp8lhm8p"]), \
             patch("backend.devices.core.subprocess.run", side_effect=_fake_arm_run), \
             patch("backend.devices.core.time.sleep"):
            arm_res = dm_arm.arm_wireless_adb()

        self.assertEqual(arm_res["status"], "ok")
        self.assertEqual(arm_res["wireless_device"], "192.168.0.104:5555")
        self.assertIn("adb_allowed_connection_time=0", arm_res["settings_applied"])
        self.assertIn("wifi_sleep_policy=2", arm_res["settings_applied"])
        self.assertEqual(dm_arm.connected_devices[0], "192.168.0.104:5555")
        self.assertTrue(any(c[-2:] == ["tcpip", "5555"] for c in arm_cmds))

    def test_file_explorer_organize_subfolder_categories_and_protect_projects(self):
        from backend.desktop.controllers.file_explorer_controller import FileExplorerController
        from backend.planner.core import PlannerCore

        with tempfile.TemporaryDirectory() as tmpd:
            downloads_dir = Path(tmpd) / "Downloads"
            audio_sub = downloads_dir / "Audio"
            nested_docs = audio_sub / "Documents"
            proj_dir = downloads_dir / "MyWebProject"
            audio_sub.mkdir(parents=True)
            nested_docs.mkdir(parents=True)
            proj_dir.mkdir(parents=True)

            # Misplaced files inside Downloads/Audio and nested Downloads/Audio/Documents
            (audio_sub / "track.mp3").write_bytes(b"mp3")
            (audio_sub / "photo.png").write_bytes(b"png")
            (nested_docs / "invoice.pdf").write_bytes(b"pdf")
            # Loose top-level file
            (downloads_dir / "notes.txt").write_text("hi", encoding="utf-8")
            # Project repo must NOT be torn apart
            (proj_dir / "package.json").write_text('{"name":"demo"}', encoding="utf-8")
            (proj_dir / "hero.png").write_bytes(b"proj-img")

            ctrl = FileExplorerController()
            with patch.dict(
                FileExplorerController.KNOWN_FOLDERS,
                {"downloads": str(downloads_dir)},
                clear=False,
            ):
                ok = ctrl.organize_folder(str(downloads_dir))
                self.assertTrue(ok)

                # Misplaced files inside Audio/ landed in sibling Documents/ and Images/
                self.assertTrue((downloads_dir / "Audio" / "track.mp3").exists())
                self.assertTrue((downloads_dir / "Images" / "photo.png").exists())
                self.assertTrue((downloads_dir / "Documents" / "invoice.pdf").exists())
                self.assertTrue((downloads_dir / "Documents" / "notes.txt").exists())
                self.assertFalse((audio_sub / "photo.png").exists())
                self.assertFalse(nested_docs.exists())
                # Project folder left intact
                self.assertTrue((proj_dir / "hero.png").exists())

                # Verify natural-language planner parses subfolder & preposition order cleanly
                planner = PlannerCore(AIProviderManager())
                plan_dl = planner._heuristic_plan("organize documents, images and audio in downloads")
                self.assertIsNotNone(plan_dl)
                self.assertEqual(plan_dl.tasks[0].action_metadata.get("entity"), "downloads")

                plan_sub = planner._heuristic_plan("organize audio folder in downloads")
                self.assertIsNotNone(plan_sub)
                self.assertEqual(plan_sub.tasks[0].action_metadata.get("entity"), "audio in downloads")
                self.assertEqual(ctrl._resolve_target_folder("audio in downloads").lower(), str(audio_sub).lower())

    def test_phase0b_security_tunnel_auth_skill_ast_terminal_allowlist_and_credentials(self):
        import os
        from fastapi.testclient import TestClient
        from backend.capabilities.skill_engine import HermesSkillEngine, validate_skill_ast
        from backend.desktop.controllers.terminal_controller import TerminalWorkspaceController, validate_readonly_command
        from backend.services.credentials import CredentialsManager
        from backend.core.auth import remote_auth

        # 1. Remote /mobile and forwarded /api/skills/synthesize must reject unauthenticated callers with 401
        client = TestClient(ada_main.app)
        with patch.dict(os.environ, {"ADA_MOBILE_PIN": "918273"}):
            remote_auth._failed_attempts.clear()
            remote_auth._locked_until.clear()

            r_mobile = client.get("/mobile")
            self.assertEqual(r_mobile.status_code, 401)
            self.assertIn("ADA MARK VII", r_mobile.text)

            r_remote_synth = client.post(
                "/api/skills/synthesize",
                json={"name": "bad", "code": "def run(**k):\n return {'status': 'SUCCESS'}"},
                headers={"cf-connecting-ip": "203.0.113.5", "host": "demo.trycloudflare.com"},
            )
            self.assertEqual(r_remote_synth.status_code, 401)

            # Valid PIN login unlocks session cookie & bearer token
            r_login = client.post("/api/cloud/auth/login", json={"pin": "918273"}, headers={"cf-connecting-ip": "203.0.113.5"})
            self.assertEqual(r_login.status_code, 200)
            tok = r_login.json().get("token")
            self.assertTrue(tok)

            r_mobile_auth = client.get("/mobile", headers={"Authorization": f"Bearer {tok}"})
            self.assertEqual(r_mobile_auth.status_code, 200)

            # 5 failed logins trigger rate-limit lockout + auto-kill tunnel callback
            killed = []
            prev_cb = remote_auth._on_lockout_callback
            remote_auth.set_on_lockout_callback(lambda: killed.append(True))
            try:
                for _ in range(5):
                    r_bad = client.post(
                        "/api/cloud/auth/login",
                        json={"pin": "000000"},
                        headers={"cf-connecting-ip": "198.51.100.44"},
                    )
                self.assertEqual(r_bad.status_code, 429)
                self.assertTrue(killed)
            finally:
                remote_auth.set_on_lockout_callback(prev_cb)
                remote_auth._failed_attempts.clear()
                remote_auth._locked_until.clear()

        # 2. Skill AST sandbox rejects subprocess / eval / rmtree, stages valid skill in pending/ until approved
        bad_ok, bad_reason = validate_skill_ast("import subprocess\ndef run(**kwargs):\n    return {'status': 'SUCCESS'}")
        self.assertFalse(bad_ok)
        self.assertIn("subprocess", bad_reason)

        with tempfile.TemporaryDirectory() as tmp_skills:
            eng = HermesSkillEngine(skills_dir=tmp_skills)
            rej = eng.synthesize_skill("evil_sub", "import subprocess\ndef run(**k):\n    return {}")
            self.assertEqual(rej["status"], "REJECTED")

            staged = eng.synthesize_skill("safe_clock", "import time\ndef run(**k):\n    return {'status': 'SUCCESS', 'ts': int(time.time())}")
            self.assertEqual(staged["status"], "PENDING_APPROVAL")
            # Cannot execute before manual approval
            pre_run = eng.execute_skill("safe_clock")
            self.assertEqual(pre_run["status"], "PENDING_APPROVAL")
            # Approve then execute cleanly
            app_res = eng.approve_skill("safe_clock")
            self.assertEqual(app_res["status"], "APPROVED")
            post_run = eng.execute_skill("safe_clock")
            self.assertEqual(post_run["status"], "SUCCESS")

        # 3. Terminal allowlist blocks destructive/piped/encoded commands while permitting read-only checks
        ok_ro, _ = validate_readonly_command("Get-Process")
        self.assertTrue(ok_ro)
        ok_git, _ = validate_readonly_command("git status")
        self.assertTrue(ok_git)
        for bad_cmd in (
            "Remove-Item -Recurse -Force C:\\Temp",
            "powershell -EncodedCommand ZQBjAGgAbwA=",
            "Get-Process | Stop-Process",
            "whoami; del test.txt",
        ):
            allowed, _ = validate_readonly_command(bad_cmd)
            self.assertFalse(allowed, f"Command should be blocked: {bad_cmd}")

        term = TerminalWorkspaceController()
        self.assertFalse(term.execute("run_command", "Remove-Item -Recurse C:\\Windows"))

        # 4. CredentialsManager no longer uses legacy hardcoded key, and mock OAuth callback returns 501 by default
        cm = CredentialsManager()
        self.assertNotEqual(cm._key, b"tY2w9v3kG3wK7i8m8j9V7m2P0x1L4n6F8o9V2b3N5m8=")
        r_oauth = client.get("/auth/github/callback?code=abc")
        self.assertEqual(r_oauth.status_code, 501)

    async def test_phase1_action_guard_real_verification_undo_and_audit_log(self):
        import os
        from backend.core.permissions import permission_manager, ActionTier
        from backend.database.action_log import ActionAuditLog
        from backend.kernel.undo_manager import UndoManager
        from backend.kernel.schema import KernelRequest, KernelState
        from backend.desktop.controllers.file_explorer_controller import FileExplorerController
        from backend.verification.core import VerificationManager
        from backend.verification.registry import VerificationRegistry
        from backend.verification.strategies import FilesystemVerification, ResultVerification, WindowAndProcessVerification
        from backend.verification.schema import VerificationContext, VerificationLevel, VerificationStatus

        # 1. Tier classification check
        self.assertEqual(permission_manager.classify_action("get_battery"), ActionTier.AUTO)
        self.assertEqual(permission_manager.classify_action("send_message"), ActionTier.CONFIRM)
        self.assertEqual(permission_manager.classify_action("delete_files"), ActionTier.DRY_RUN_THEN_CONFIRM)
        self.assertEqual(permission_manager.classify_action("run_command", entity="Get-Process"), ActionTier.AUTO)
        self.assertEqual(permission_manager.classify_action("run_command", entity="Invoke-WebRequest http://x"), ActionTier.CONFIRM)

        # 2. Real FilesystemVerification verifies actual presence/absence
        with tempfile.TemporaryDirectory() as tmpd:
            reg = VerificationRegistry()
            reg.register_strategy(ResultVerification())
            reg.register_strategy(FilesystemVerification())
            reg.register_strategy(WindowAndProcessVerification())
            vm = VerificationManager(reg)

            existing = Path(tmpd) / "ok.txt"
            existing.write_text("ada", encoding="utf-8")
            missing = Path(tmpd) / "missing.txt"

            rep_ok = await vm.verify_task(VerificationContext(
                execution_id="e1", task_id="t1", tool_id="desktop",
                level=VerificationLevel.STANDARD,
                output_data={"output": "created"},
                expected_state={"file_exists": str(existing)},
            ))
            self.assertEqual(rep_ok.status, VerificationStatus.SUCCESS)

            rep_fail = await vm.verify_task(VerificationContext(
                execution_id="e1", task_id="t2", tool_id="desktop",
                level=VerificationLevel.STANDARD,
                output_data={"output": "created"},
                expected_state={"file_exists": str(missing)},
            ))
            self.assertIn(rep_fail.status, (VerificationStatus.FAILED, VerificationStatus.RETRY_REQUIRED))

            # 3. Audit Log + Undo Manager rollback for organized files
            db_file = Path(tmpd) / "audit.db"
            audit = ActionAuditLog(db_path=str(db_file))
            undo_mgr = UndoManager(audit_log=audit)

            dl_dir = Path(tmpd) / "Downloads"
            dl_dir.mkdir()
            (dl_dir / "doc.pdf").write_bytes(b"pdf")
            (dl_dir / "pic.png").write_bytes(b"png")

            ctrl = FileExplorerController()
            with patch.dict(FileExplorerController.KNOWN_FOLDERS, {"downloads": str(dl_dir)}, clear=False):
                self.assertTrue(ctrl.organize_folder(str(dl_dir)))
            self.assertTrue((dl_dir / "Documents" / "doc.pdf").exists())
            self.assertTrue(ctrl.last_undo_data)

            row_id = audit.log_action(
                execution_id="exec_u1", task_id="task_u1", intent="organize_folder",
                app="explorer", entity=str(dl_dir), risk_tier="DRY_RUN_THEN_CONFIRM",
                status="verified", verification_status="SUCCESS", output_summary=ctrl.last_result or "",
                undo_type=ctrl.last_undo_data["undo_type"], undo_payload=ctrl.last_undo_data,
            )
            self.assertGreater(row_id, 0)
            undo_res = undo_mgr.undo_last()
            self.assertEqual(undo_res["status"], "SUCCESS")
            self.assertTrue((dl_dir / "doc.pdf").exists())
            self.assertTrue((dl_dir / "pic.png").exists())

        # 4. Strict ActionGuard confirmation flow in KernelPipeline (stages then executes on 'yes')
        if ada_main.kernel.state_manager.current_state != KernelState.IDLE:
            await ada_main.kernel.startup()
        with patch.dict(os.environ, {"ADA_ACTION_GUARD_STRICT": "1"}):
            resp_ask = await ada_main.kernel.dispatch(
                KernelRequest(user_input="lock my laptop", conversation_id="conv_guard_test")
            )
            self.assertIn("Confirm action", resp_ask.content)
            pending_items = permission_manager.get_pending("conv_guard_test")
            self.assertEqual(len(pending_items), 1)

            with patch("backend.kernel.capability_router.CapabilityRouter.route_task", new=AsyncMock(return_value=True)) as m_route:
                resp_yes = await ada_main.kernel.dispatch(
                    KernelRequest(user_input="yes", conversation_id="conv_guard_test")
                )
                self.assertTrue(m_route.called)
                self.assertFalse(permission_manager.get_pending("conv_guard_test"))
                self.assertTrue(len(resp_yes.content) > 0)

    def test_phase2_focus_shield_wake_word_status_adaptive_poll_and_adb_vision_fallback(self):
        from backend.core.focus_shield import FocusShieldManager
        from backend.devices.notification_watcher import PhoneNotificationWatcher
        from backend.voice.wake_word import WakeWordService

        # 1. Focus Shield classifies fullscreen games, IDEs, and VIP/promo alerts accurately
        fs = FocusShieldManager()
        changed, mode = fs.evaluate_once(proc_name="valorant.exe", title="VALORANT", is_fullscreen=True, gpu_util=82.0)
        self.assertTrue(changed)
        self.assertEqual(mode, "gaming")

        promo = fs.classify_notification("ShopBot", "sms", "50% off sale coupon expires today!")
        self.assertFalse(promo["allow_island"])
        vip = fs.classify_notification("Devisri", "whatsapp", "Hey can we talk?")
        self.assertTrue(vip["allow_island"])
        self.assertEqual(vip["priority"], "vip")
        self.assertEqual(len(fs.drain_queued_notifications()), 1)

        changed_ide, mode_ide = fs.evaluate_once(proc_name="Code.exe", title="NOVA_AI - Visual Studio Code", is_fullscreen=False)
        self.assertTrue(changed_ide)
        self.assertEqual(mode_ide, "deep_work")

        _, mode_agy = fs.evaluate_once(proc_name="antigravity.exe", title="NOVA_AI - Antigravity", is_fullscreen=True, gpu_util=12.0)
        self.assertEqual(mode_agy, "deep_work")
        self.assertTrue(fs.classify_notification("Rohan", "linkedin", "New connection request")["allow_island"])
        self.assertFalse(fs.classify_notification("ShopBot", "linkedin", "50% off promo expires today")["allow_island"])
        fs.drain_queued_notifications()

        # 2. Adaptive phone polling backs off when phone display is asleep
        nw = PhoneNotificationWatcher()
        fake_proc = MagicMock(returncode=0, stdout="mWakefulness=Asleep\nDisplay Power: state=OFF\n")
        with patch("backend.devices.core.DeviceManager.get_connected_devices", return_value=["192.168.0.104:46731"]), \
             patch("backend.devices.notification_watcher.subprocess.run", return_value=fake_proc):
            interval = nw._get_adaptive_interval(5.0)
            self.assertGreaterEqual(interval, 20.0)

        # 3. ADB Vision UI fallback extracts coordinates when XML node is absent
        dm = DeviceManager.__new__(DeviceManager)
        dm.adb_path = "adb.exe"
        dm.connected_devices = ["192.168.0.104:42877"]
        with patch.object(dm, "get_connected_devices", return_value=["192.168.0.104:42877"]), \
             patch.object(dm, "connect", return_value=True), \
             patch.object(dm, "get_battery_level", return_value="97%"):
            self.assertEqual(dm.execute_action("getstatus", "phone"), "Your phone battery is currently at 97%.")

        with patch.object(dm, "capture_phone_screenshot", return_value=b"\x89PNG\r\n\x1a\nfake"), \
             patch("backend.vision.screen_vision.analyze_screen_question", new=AsyncMock(return_value={"answer": "940 2180"})):
            coords = dm._locate_ui_coords_with_vision_fallback("192.168.0.104:46731", None, ["missing_id"], ["send"], (10, 10))
            self.assertEqual(coords, (940, 2180))

        # 4. WakeWordService status & engine metadata
        ww = WakeWordService()
        st = ww.status()
        self.assertIn("engine", st)
        self.assertIn("non_wake_speech_filtered", st)

    async def test_phase3_clipboard_bridge_snap_to_pc_encrypted_recall_and_copilot(self):
        from backend.devices.clipboard_bridge import ClipboardBridge
        from backend.context.window_observer import WindowObserver
        from backend.vision.screen_vision import analyze_active_window_error

        # 1. ClipboardBridge filters secrets, deduplicates, and supports history search
        cb = ClipboardBridge()
        cb.write_windows_clipboard = MagicMock(return_value=True)
        cb.read_windows_clipboard = MagicMock(return_value="old_text")

        blocked = cb.push_from_phone("api_key=sk-supersecret1234567890abcdef")
        self.assertEqual(blocked["status"], "BLOCKED")

        ok_push = cb.push_from_phone("https://github.com/Codewithjainam7/Nova")
        self.assertEqual(ok_push["status"], "SUCCESS")
        self.assertEqual(len(cb.get_history("Nova")), 1)
        # Duplicate ignored in history
        cb.push_from_phone("https://github.com/Codewithjainam7/Nova")
        self.assertEqual(len(cb.get_history("Nova")), 1)

        # 2. Encrypted WindowObserver excludes sensitive windows & encrypts OCR at rest
        with tempfile.TemporaryDirectory() as tmpd:
            dbp = Path(tmpd) / "recall.db"
            obs = WindowObserver(db_path=str(dbp), cooldown_seconds=0.0, retention_days=14)
            # Banking, incognito, password managers, .env blocked cleanly
            self.assertIsNone(obs.record_snapshot("chrome.exe", "HDFC NetBanking - InPrivate", "Balance 50000"))
            self.assertIsNone(obs.record_snapshot("KeePass.exe", "KeePassXC Database", "Master Secret"))
            self.assertIsNone(obs.record_snapshot("Code.exe", ".env - NOVA_AI", "GROQ_API_KEY=12345"))

            row_id = obs.record_snapshot(
                "idea64.exe",
                "ServletApp - IntelliJ IDEA",
                "NullPointerException at UserServlet.java:42 when DB connection is null",
            )
            self.assertIsNotNone(row_id)
            hits = obs.search_recall("UserServlet NullPointerException")
            self.assertEqual(len(hits), 1)
            self.assertIn("NullPointerException", hits[0]["snippet"])

            # Encrypted on disk (plaintext never written unencrypted)
            import sqlite3 as _sq
            raw_conn = _sq.connect(str(dbp))
            enc_val = raw_conn.execute("SELECT encrypted_text FROM recall_frames WHERE id = ?", (row_id,)).fetchone()[0]
            raw_conn.close()
            self.assertNotIn("UserServlet.java", enc_val)

            obs.delete_record(row_id)
            self.assertEqual(len(obs.search_recall("UserServlet")), 0)

        # 3. Error Co-Pilot returns structured diagnosis on OCR error lines offline
        with patch("backend.core.focus_shield.FocusShieldManager.get_foreground_info", return_value=("powershell.exe", "PowerShell", False)), \
             patch("backend.vision.analysis.OCRManager.extract", new=AsyncMock(return_value=MagicMock(full_text="SyntaxError: invalid syntax on line 18"))):
            res = await analyze_active_window_error(provider_manager=None, image_bytes=b"png")
            self.assertEqual(res["status"], "ok")
            self.assertIn("SyntaxError", res["answer"])

    async def test_phase4_workflow_macro_repetition_and_mission_checkpoints(self):
        """Phase 4: WorkflowEngine resume/cancel/rollback, MacroRecorder AST+redaction, RepetitionWatcher, and Mission budgets/checkpoints."""
        from backend.kernel.workflow_engine import WorkflowEngine, WorkflowState
        from backend.kernel.undo_manager import UndoManager
        from backend.database.action_log import ActionAuditLog
        from backend.capabilities.macro_recorder import MacroRecorder
        from backend.capabilities.skill_engine import HermesSkillEngine
        from backend.proactive.repetition_watcher import RepetitionWatcher
        from backend.missions.mission_runner import MissionRunner
        from backend.planner.core import PlannerCore

        with tempfile.TemporaryDirectory() as tmpd:
            tmp_path = Path(tmpd)

            # 1. WorkflowEngine checkpoint resume + cancel + multi-step undo
            audit = ActionAuditLog(db_path=str(tmp_path / "audit.db"))
            u_mgr = UndoManager(audit_log=audit)
            wf_engine = WorkflowEngine(checkpoints_dir=tmp_path / "workflows", undo_mgr=u_mgr)

            wf = wf_engine.create_workflow(
                "Multi-step deploy test",
                [
                    {"task_id": "s1", "description": "Step 1", "max_retries": 0},
                    {"task_id": "s2", "description": "Step 2", "max_retries": 0},
                    {"task_id": "s3", "description": "Step 3", "max_retries": 0},
                ],
            )
            executed_calls = []
            fail_s2 = {"flag": True}

            async def step_exec(step, inst):
                executed_calls.append(step.step_id)
                if step.step_id == "s2" and fail_s2["flag"]:
                    raise RuntimeError("Transient network drop")
                return {"success": True, "output": f"done {step.step_id}"}

            first_run = await wf_engine.run_workflow(wf.workflow_id, step_exec, resume=False)
            self.assertEqual(first_run.state, WorkflowState.FAILED.value)
            self.assertEqual(first_run.completed_steps, ["s1"])

            # Resume from s2 without re-running s1
            fail_s2["flag"] = False
            executed_calls.clear()
            resumed = await wf_engine.run_workflow(wf.workflow_id, step_exec, resume=True)
            self.assertEqual(resumed.state, WorkflowState.COMPLETED.value)
            self.assertEqual(executed_calls, ["s2", "s3"])

            # 2. MacroRecorder redacts passwords/banking windows & stages AST-validated skill in pending/
            s_dir = tmp_path / "skills"
            p_dir = s_dir / "pending"
            s_eng = HermesSkillEngine(skills_dir=str(s_dir))
            rec = MacroRecorder(engine=s_eng)
            rec.start_recording("weekly_report_flow")
            r_secret = rec.record_step("fill_field", "chrome.exe", "HDFC NetBanking", target="input#password", value="MySecret123")
            self.assertEqual(r_secret["status"], "REDACTED")
            rec.record_step("open_url", "chrome.exe", "Reports Portal", target="https://portal.example.com/weekly")
            rec.record_step("file_move", "explorer.exe", "Downloads", target="C:/Reports")
            syn = await rec.stop_and_synthesize(provider_manager=None)
            self.assertEqual(syn["status"], "PENDING_APPROVAL")
            self.assertEqual(syn["redacted_count"], 1)
            self.assertTrue((p_dir / "weekly_report_flow.py").exists())
            exec_pending = s_eng.execute_skill("weekly_report_flow")
            self.assertEqual(exec_pending["status"], "PENDING_APPROVAL")
            s_eng.approve_skill("weekly_report_flow")
            dry_res = s_eng.execute_skill("weekly_report_flow", dry_run=True)
            self.assertEqual(dry_res["result"]["status"], "DRY_RUN")

            # 3. RepetitionWatcher spots repetitive form entries and requires explicit approval
            rw = RepetitionWatcher(window_seconds=180.0, min_repetitions=3, cooldown_seconds=120.0)
            self.assertIsNone(rw.record_event("form_fill", "chrome.exe", "Student Intake Form", url="https://forms.test/1", target="#name"))
            self.assertIsNone(rw.record_event("form_fill", "chrome.exe", "Student Intake Form", url="https://forms.test/1", target="#email"))
            sug = rw.record_event("form_fill", "chrome.exe", "Student Intake Form", url="https://forms.test/1", target="#phone")
            self.assertIsNotNone(sug)
            self.assertEqual(sug.status, "pending")
            mock_pw = AsyncMock(return_value={"filled": 2})
            acc = await rw.accept_suggestion(sug.suggestion_id, form_rows=[{"#name": "A"}, {"#name": "B"}], playwright_runner=mock_pw)
            self.assertEqual(acc["status"], "COMPLETED")
            self.assertEqual(acc["filled"], 2)
            mock_pw.assert_awaited_once()

            # 4. MissionRunner enforces budgets & checkpoints subtasks cleanly
            mock_pm = MagicMock()
            mock_pm.generate = AsyncMock(side_effect=[
                MagicMock(content='["Subtask A", "Subtask B"]', usage={"total_tokens": 50}),
                MagicMock(content="### Deliverable A\nDone.", usage={"total_tokens": 120}),
                MagicMock(content="### Deliverable B\nDone.", usage={"total_tokens": 120}),
                MagicMock(content="Completed A and B.", usage={"total_tokens": 40}),
            ])
            mr = MissionRunner(mock_pm, reports_dir=tmp_path / "reports", missions_dir=tmp_path / "missions", max_llm_calls=10)
            paused = await mr.execute_mission("Research Edge AI", mission_id="m1", stop_after_step=1)
            self.assertEqual(paused["status"], "PAUSED")
            self.assertEqual(paused["completed_steps"], ["plan_subtasks", "subtask_0"])
            done = await mr.resume_mission("m1")
            self.assertEqual(done["status"], "COMPLETED")
            self.assertEqual(done["llm_calls_used"], 4)

            # Budget exhaustion guard
            mock_pm_low = MagicMock()
            mock_pm_low.generate = AsyncMock(return_value=MagicMock(content='["S1", "S2"]', usage={"total_tokens": 50}))
            mr_low = MissionRunner(mock_pm_low, reports_dir=tmp_path / "reports2", missions_dir=tmp_path / "missions2", max_llm_calls=1)
            budget_stop = await mr_low.execute_mission("Exhaust budget test", mission_id="m_low")
            self.assertEqual(budget_stop["status"], "PAUSED_BUDGET")

            # 5. Compound planner handles STT typos and chain connectors
            planner = PlannerCore(provider_manager=mock_pm)
            cplan = planner._try_compound_plan("open notepad and after that organize downloads")
            self.assertIsNotNone(cplan)
            self.assertEqual(len(cplan.tasks), 2)

    async def test_phase5_ollama_workspace_ghost_scribe_and_briefing(self):
        """Phase 5: Ollama offline fallback & gaming GPU pause, WorkspaceProfiles, RAM-only Ghost Scribe, and grounded Briefing."""
        from backend.providers.adapters.ollama import OllamaProvider
        from backend.providers.schema import GenerationRequest, Message, Role, ProviderType
        from backend.services.workspace_profiles import WorkspaceProfileManager
        from backend.voice.ghost_scribe import GhostScribeBuffer
        from backend.proactive.briefing import BriefingEngine
        from backend.database.action_log import ActionAuditLog
        from backend.core.focus_shield import focus_shield

        # 1. Ollama adapter works cleanly and pauses for Gaming Focus Shield
        ollama = OllamaProvider(base_url="http://127.0.0.1:11434", default_model="qwen2.5:3b")
        req = GenerationRequest(messages=[Message(role=Role.USER, content="hi")])

        prev_override = focus_shield.override
        try:
            focus_shield.set_override("normal")
            fake_resp = MagicMock(status_code=200)
            fake_resp.json.return_value = {
                "message": {"content": "Offline neural response ready."},
                "prompt_eval_count": 5,
                "eval_count": 6,
            }
            fake_client = AsyncMock()
            fake_client.__aenter__ = AsyncMock(return_value=fake_client)
            fake_client.__aexit__ = AsyncMock(return_value=False)
            fake_client.post = AsyncMock(return_value=fake_resp)

            with patch("httpx.AsyncClient", return_value=fake_client):
                gen_res = await ollama.generate(req)
            self.assertEqual(gen_res.provider_used, ProviderType.OLLAMA)
            self.assertIn("Offline neural response", gen_res.content)

            focus_shield.set_override("gaming")
            with self.assertRaises(RuntimeError):
                await ollama.generate(req)
        finally:
            focus_shield.set_override(prev_override)

        with tempfile.TemporaryDirectory() as tmpd:
            tmp_path = Path(tmpd)

            # 2. WorkspaceProfileManager filters tokens/incognito and restores cleanly
            wp_mgr = WorkspaceProfileManager(profiles_dir=tmp_path / "workspaces")
            saved = wp_mgr.save_profile(
                name="coding",
                ide_paths=["D:/NOVA_AI"],
                terminal_cwds=["D:/NOVA_AI/backend"],
                urls=[
                    "https://github.com/Codewithjainam7/Nova",
                    "https://auth.example.com/callback?access_token=secret123",
                    "https://bank.local/netbanking",
                ],
                note="Resume Phase 5",
            )
            self.assertEqual(saved["profile"]["urls"], ["https://github.com/Codewithjainam7/Nova"])
            launched = []
            restored = wp_mgr.restore_profile("coding", launcher_fn=lambda k, t: launched.append((k, t)))
            self.assertEqual(restored["status"], "RESTORED")
            self.assertEqual(launched, [
                ("ide", "D:/NOVA_AI"),
                ("terminal", "D:/NOVA_AI/backend"),
                ("url", "https://github.com/Codewithjainam7/Nova"),
            ])

            # 3. GhostScribeBuffer is opt-in, RAM-only, prunes >60s chunks, and clears cleanly
            scribe = GhostScribeBuffer(max_seconds=60.0)
            self.assertFalse(scribe.active)
            self.assertFalse(scribe.ingest_chunk(b"\x00" * 3200, timestamp=100.0))
            scribe.start()
            self.assertTrue(scribe.ingest_chunk(b"\x01\x00" * 16000, timestamp=100.0))  # 1s at t=100
            self.assertTrue(scribe.ingest_chunk(b"\x02\x00" * 16000, timestamp=170.0))  # prunes t=100 (>60s old)
            self.assertEqual(scribe.status()["chunk_count"], 1)
            self.assertTrue(scribe.status()["disk_persisted"] is False)
            sum_res = await scribe.summarize_recent(provider_manager=None, transcriber_fn=lambda wav: "Deploy approved at 4pm.")
            self.assertEqual(sum_res["status"], "OK")
            self.assertIn("Deploy approved", sum_res["summary"])
            scribe.stop(clear_on_stop=True)
            self.assertEqual(scribe.status()["chunk_count"], 0)

            # 4. BriefingEngine cites real ActionAuditLog metrics
            audit = ActionAuditLog(db_path=str(tmp_path / "brief_audit.db"))
            audit.log_action("ex1", "t1", "organize_folder", "explorer", "downloads", status="verified")
            audit.log_action("ex2", "t2", "open_app", "chrome", "", status="verified")
            mock_pm = MagicMock()
            mock_pm.generate = AsyncMock(side_effect=RuntimeError("offline fallback check"))
            engine = BriefingEngine(mock_pm)
            with patch("backend.devices.core.DeviceManager.get_connected_devices", return_value=[]):
                briefing_txt = await engine.generate_comprehensive_briefing(audit_log=audit)
            self.assertIn("2 verified action(s)", briefing_txt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
