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


if __name__ == "__main__":
    unittest.main(verbosity=2)
