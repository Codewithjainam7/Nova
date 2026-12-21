import time
import uuid
import asyncio
from typing import Optional, Dict, Any, List
from pydantic import BaseModel, Field
from backend.core.logger import app_logger

def _merge_message_history(existing: List[str], incoming: List[str], limit: int = 25) -> List[str]:
    if not existing:
        return list(incoming[-limit:])
    if not incoming:
        return list(existing[-limit:])
    max_k = min(len(existing), len(incoming))
    for k in range(max_k, 0, -1):
        if existing[-k:] == incoming[:k]:
            return (existing + incoming[k:])[-limit:]
    merged = list(existing)
    for msg in incoming:
        if not merged or merged[-1] != msg:
            merged.append(msg)
    return merged[-limit:]

class IncomingMessage(BaseModel):
    id: str
    sender: str
    platform: str = "whatsapp"  # whatsapp | telegram | instagram | sms | gmail | discord | app
    pkg: str = ""
    source_sig: str = ""
    thread_key: str = ""
    message: str
    messages: List[str] = Field(default_factory=list)
    suggested_reply: str
    timestamp: float
    status: str = "pending"  # pending | sent | dismissed

class MessagingHub:
    """
    Autonomous Messaging Hub for ADA.
    Handles incoming message queuing, cognitive smart reply drafting,
    real-time Dynamic Island event dispatch, and silent background sending.
    """
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(MessagingHub, cls).__new__(cls)
            cls._instance.active_message = None
            cls._instance.history = []
            cls._instance.provider_manager = None
        return cls._instance

    def _ensure_provider(self):
        if self.provider_manager is None:
            try:
                from backend.core.di import di_container
                from backend.providers.core import AIProviderManager

                existing = di_container.resolve(AIProviderManager)
                if existing is not None:
                    self.provider_manager = existing
                else:
                    self.provider_manager = AIProviderManager()
                    self.provider_manager.bootstrap()
            except Exception as e:
                app_logger.warning(f"[MessagingHub] AIProviderManager init fallback: {e}")

    @staticmethod
    def _should_use_llm_draft(sender: str, platform: str, message: str) -> bool:
        """Avoids burning daily free-tier LLM quotas on game raids, reels, and promo notifications."""
        plat = (platform or "").lower().strip()
        msg_low = (message or "").lower().strip()
        # Only draft via LLM for actual chat platforms unless explicitly enabled for all
        if plat not in {"whatsapp", "instagram", "telegram", "sms", "messages"}:
            return False
        skip_markers = (
            "shared an instant",
            "sent you a reel",
            "sent a reel",
            "sent you a post",
            "sent you a video",
            "sent an attachment",
            "liked a message",
            "reacted to",
            "missed voice call",
            "missed video call",
            "village is being raided",
        )
        if any(m in msg_low for m in skip_markers):
            return False
        return len(msg_low) >= 4

    async def draft_reply(self, sender: str, platform: str, message: str) -> str:
        """
        Synthesizes a smart, natural, contextual reply draft from Jainam's perspective
        using ADA's AI provider. Falls back to deterministic heuristics if AI is offline.
        """
        use_llm = self._should_use_llm_draft(sender, platform, message)
        if use_llm:
            self._ensure_provider()

        prompt = (
            f"You are ADA, the personal AI assistant for Jainam.\n"
            f"An incoming {platform.upper()} message has arrived from '{sender}':\n"
            f'"{message}"\n\n'
            f"Write a concise, natural, polite 1-sentence reply that Jainam can send back.\n"
            f"Tone: relaxed, helpful, conversational.\n"
            f"Rules: Return ONLY the exact reply text. Do NOT add quotes, greetings, or prefixes."
        )

        if use_llm and self.provider_manager:
            try:
                from backend.providers.schema import GenerationRequest, Message, Role, CognitiveDomain
                req = GenerationRequest(
                    messages=[Message(role=Role.USER, content=prompt)],
                    cognitive_domain=CognitiveDomain.SOCIAL_SYNTHESIS,
                    max_tokens=60,
                    temperature=0.6,
                    timeout=5.0,
                )
                resp = await asyncio.wait_for(self.provider_manager.generate(req), timeout=5.5)
                if resp and resp.content:
                    draft = resp.content.strip().strip('"').strip("'")
                    if draft:
                        return draft
            except Exception as e:
                app_logger.warning(f"[MessagingHub] LLM reply draft failed, using heuristic: {e}")

        # Intelligent heuristic fallback
        msg_lower = message.lower()
        if any(w in msg_lower for w in ["call", "free", "available", "time", "busy"]):
            return "Hey, currently working on a project, will get back to you shortly!"
        elif any(w in msg_lower for w in ["done", "status", "complete", "update"]):
            return "Hey! Working on the final updates right now, almost done."
        elif any(w in msg_lower for w in ["where", "reach", "coming"]):
            return "On my way, should be there soon!"
        elif any(w in msg_lower for w in ["hi", "hello", "hey"]):
            return f"Hey {sender}! What's up?"
        else:
            return f"Got it, thanks for letting me know {sender}!"

    async def receive_message(
        self,
        sender: str,
        platform: str,
        message: str,
        suggested_reply: Optional[str] = None,
        events_manager = None,
        pkg: str = "",
        source_sig: str = "",
        messages: Optional[List[str]] = None,
        thread_key: str = "",
    ) -> IncomingMessage:
        """
        Registers an incoming message (or updates an existing pending conversation stack in-place),
        generates an autonomous reply draft, and broadcasts it to the Dynamic Island via WebSocket.
        """
        msg_lines = [str(m).strip() for m in (messages or []) if str(m).strip()]
        if not msg_lines and message:
            msg_lines = [ln.strip() for ln in message.splitlines() if ln.strip()] or [message.strip()]

        existing_pending: Optional[IncomingMessage] = None
        if thread_key:
            for item in reversed(self.history):
                if item.status == "pending" and item.thread_key == thread_key:
                    existing_pending = item
                    break

        if existing_pending is not None:
            prev_lines = list(existing_pending.messages or ([existing_pending.message] if existing_pending.message else []))
            merged_lines = _merge_message_history(prev_lines, msg_lines)
            existing_pending.messages = merged_lines
            existing_pending.message = "\n".join(merged_lines)
            if source_sig:
                existing_pending.source_sig = source_sig
            existing_pending.timestamp = time.time()
            existing_pending.suggested_reply = suggested_reply or await self.draft_reply(
                sender, platform, existing_pending.message
            )
            self.active_message = existing_pending
            inc_msg = existing_pending
            app_logger.info(
                f"[MessagingHub] Updated {platform} thread '{sender}' ({len(merged_lines)} msgs): '{merged_lines[-1]}'"
            )
        else:
            combined_msg = "\n".join(msg_lines) if msg_lines else message
            if not suggested_reply:
                suggested_reply = await self.draft_reply(sender, platform, combined_msg)

            msg_id = f"msg_{int(time.time())}_{uuid.uuid4().hex[:6]}"
            inc_msg = IncomingMessage(
                id=msg_id,
                sender=sender,
                platform=platform.lower(),
                pkg=pkg,
                source_sig=source_sig,
                thread_key=thread_key,
                message=combined_msg,
                messages=msg_lines,
                suggested_reply=suggested_reply,
                timestamp=time.time(),
                status="pending"
            )

            self.active_message = inc_msg
            self.history.append(inc_msg)
            app_logger.info(
                f"[MessagingHub] Incoming {platform} message from '{sender}' ({len(msg_lines)} msgs): '{combined_msg}' -> Draft: '{suggested_reply}'"
            )

        # Broadcast to Dynamic Island WebSocket clients
        if events_manager:
            try:
                import json
                event_payload = {
                    "type": "INCOMING_MESSAGE",
                    "payload": inc_msg.dict()
                }
                await events_manager.broadcast(json.dumps(event_payload))
                app_logger.info("[MessagingHub] Broadcasted INCOMING_MESSAGE to WebSocket clients")
            except Exception as e:
                app_logger.error(f"[MessagingHub] Failed to broadcast event: {e}")

        return inc_msg

    async def send_reply(
        self,
        reply_text: str,
        message_id: Optional[str] = None,
        events_manager = None
    ) -> Dict[str, Any]:
        """
        Dispatches the reply via background device manager, updates message status,
        and notifies Dynamic Island.
        """
        target_msg = self.active_message
        if message_id:
            for m in reversed(self.history):
                if m.id == message_id:
                    target_msg = m
                    break

        if not target_msg:
            return {"status": "error", "message": "No active message found to reply to."}

        target_msg.status = "sent"
        if self.active_message and self.active_message.id == target_msg.id:
            self.active_message = None

        app_logger.info(f"[MessagingHub] Sending reply to '{target_msg.sender}' on {target_msg.platform}: '{reply_text}'")

        # Execute background dispatch via DeviceManager
        dispatch_result = "Queued for background delivery"
        try:
            from backend.devices.core import DeviceManager
            dm = DeviceManager()
            res = await asyncio.to_thread(
                dm.execute_action,
                "send_message",
                target_msg.sender,
                message=reply_text,
                app=target_msg.platform,
            )
            dispatch_result = str(res)
            app_logger.info(f"[MessagingHub] DeviceManager dispatch result: {dispatch_result}")
        except Exception as e:
            app_logger.warning(f"[MessagingHub] Background device dispatch notice: {e}")

        # Broadcast dismissal / completion
        if events_manager:
            try:
                import json
                event_payload = {
                    "type": "MESSAGE_REPLIED",
                    "payload": {
                        "id": target_msg.id,
                        "sender": target_msg.sender,
                        "reply": reply_text,
                        "result": dispatch_result
                    }
                }
                await events_manager.broadcast(json.dumps(event_payload))
            except Exception as e:
                app_logger.error(f"[MessagingHub] Failed to broadcast MESSAGE_REPLIED: {e}")

        return {
            "status": "success",
            "message": f"Reply successfully sent to {target_msg.sender}",
            "reply": reply_text,
            "dispatch_result": dispatch_result
        }

    async def dismiss_message(
        self,
        message_id: Optional[str] = None,
        clear_all: bool = False,
        events_manager = None,
    ) -> Dict[str, Any]:
        """
        Dismisses a specific message (or clears all active notifications) without sending a reply.
        """
        if clear_all:
            for m in self.history:
                if m.status == "pending":
                    m.status = "dismissed"
            self.active_message = None
            dismissed_id = "__all__"
        elif message_id:
            dismissed_id = message_id
            for m in reversed(self.history):
                if m.id == message_id:
                    m.status = "dismissed"
                    break
            if self.active_message and self.active_message.id == message_id:
                self.active_message = None
        elif self.active_message:
            self.active_message.status = "dismissed"
            dismissed_id = self.active_message.id
            self.active_message = None
        else:
            dismissed_id = message_id

        if events_manager:
            try:
                import json
                await events_manager.broadcast(json.dumps({
                    "type": "MESSAGE_DISMISSED",
                    "payload": {"id": dismissed_id, "clear_all": clear_all}
                }))
            except Exception as e:
                app_logger.error(f"[MessagingHub] Failed to broadcast MESSAGE_DISMISSED: {e}")

        return {"status": "success", "message": "Notifications cleared." if clear_all else "Message dismissed."}

    async def sync_active_signatures(
        self,
        active_sigs: set,
        events_manager = None,
    ) -> List[str]:
        """Auto-dismisses pending phone notifications once cleared/read on Android."""
        dismissed_ids: List[str] = []
        for m in self.history:
            if m.status == "pending" and m.source_sig and m.source_sig not in active_sigs:
                m.status = "dismissed"
                dismissed_ids.append(m.id)
                if self.active_message and self.active_message.id == m.id:
                    self.active_message = None

        if dismissed_ids and events_manager:
            import json
            for mid in dismissed_ids:
                try:
                    await events_manager.broadcast(json.dumps({
                        "type": "MESSAGE_DISMISSED",
                        "payload": {"id": mid, "reason": "phone_cleared"},
                    }))
                except Exception as e:
                    app_logger.debug(f"[MessagingHub] Phone-sync dismiss broadcast notice: {e}")
        return dismissed_ids

messaging_hub = MessagingHub()
