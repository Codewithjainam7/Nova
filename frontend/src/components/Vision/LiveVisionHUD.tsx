import React, { useEffect, useRef } from 'react';
import { speakResponse, isAdaSpeaking } from '../../hooks/useVoiceRecognition';
import { useWidgetStore } from '../../store/useWidgetStore';

interface LiveVisionHUDProps {
  isOpen: boolean;
  onClose?: () => void;
  onRecognizedGreeting?: (greeting: string) => void;
}

const getCameraStreamWithTimeout = async (timeoutMs = 2800): Promise<MediaStream | null> => {
  if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
    return null;
  }
  const req = navigator.mediaDevices.getUserMedia({
    video: { width: { ideal: 1280 }, height: { ideal: 720 }, facingMode: 'user' },
    audio: false,
  });
  const timeout = new Promise<null>((resolve) => setTimeout(() => resolve(null), timeoutMs));
  try {
    return await Promise.race([req, timeout]);
  } catch (err) {
    console.warn('[ADA LiveVision] getUserMedia fallback to backend optics:', err);
    return null;
  }
};

const captureNonBlankFrame = (vid: HTMLVideoElement): string | null => {
  if (!vid || vid.readyState < 2 || !vid.videoWidth || !vid.videoHeight || vid.paused || vid.ended) {
    return null;
  }
  const canvas = document.createElement('canvas');
  const targetW = Math.min(vid.videoWidth, 640);
  const targetH = Math.max(1, Math.round((vid.videoHeight / vid.videoWidth) * targetW));
  canvas.width = targetW;
  canvas.height = targetH;
  const ctx = canvas.getContext('2d');
  if (!ctx) return null;

  ctx.drawImage(vid, 0, 0, targetW, targetH);
  const pw = Math.min(20, targetW);
  const ph = Math.min(20, targetH);
  const cx = Math.max(0, Math.floor((targetW - pw) / 2));
  const cy = Math.max(0, Math.floor((targetH - ph) / 2));
  let maxChannel = 0;
  for (const [sx, sy] of [[cx, cy], [0, 0]]) {
    const patch = ctx.getImageData(sx, sy, pw, ph).data;
    for (let i = 0; i < patch.length; i += 4) {
      const lum = patch[i] + patch[i + 1] + patch[i + 2];
      if (lum > maxChannel) maxChannel = lum;
    }
  }
  if (maxChannel < 3) return null;
  return canvas.toDataURL('image/jpeg', 0.84);
};

/**
 * Headless Real-Time Recognition Controller.
 * Turns on the webcam cleanly without rendering any video/image popup window on screen.
 * Uses Electron WebRTC when ready and automatically falls back to warm backend OpenCV capture.
 */
export const LiveVisionHUD: React.FC<LiveVisionHUDProps> = ({ isOpen, onRecognizedGreeting }) => {
  const { setLiveRecognizedNames } = useWidgetStore();
  const ownedStreamRef = useRef<MediaStream | null>(null);
  const hiddenVideoRef = useRef<HTMLVideoElement | null>(null);
  const lastGreetedRef = useRef<Map<string, number>>(new Map());
  const lastSpokenSigRef = useRef<string>('');
  const lastLiveGreetAtRef = useRef<number>(0);
  const lastLiveGreetCountRef = useRef<number>(0);
  const missStreakRef = useRef<number>(0);
  const onGreetingRef = useRef(onRecognizedGreeting);

  useEffect(() => {
    onGreetingRef.current = onRecognizedGreeting;
  }, [onRecognizedGreeting]);

  useEffect(() => {
    if (!isOpen) {
      setLiveRecognizedNames([]);
      return;
    }

    let cancelled = false;
    let timerId: ReturnType<typeof setTimeout> | null = null;
    let useBackendCam = false;
    let webrtcWaitCount = 0;
    lastGreetedRef.current.clear();
    lastSpokenSigRef.current = '';
    lastLiveGreetAtRef.current = 0;
    lastLiveGreetCountRef.current = 0;
    missStreakRef.current = 0;

    const startHeadlessLiveVision = async () => {
      console.info('[ADA LiveVision] Starting headless live camera recognition');

      let stream: MediaStream | null = null;
      const capShared = (window as any).__adaCaptureCameraFrame;
      if (typeof capShared !== 'function' || !capShared()) {
        try {
          const getExisting = (window as any).__adaGetCameraStream;
          if (typeof getExisting === 'function') {
            const existing = getExisting();
            if (existing && existing.getVideoTracks().some((t: MediaStreamTrack) => t.readyState === 'live')) {
              stream = existing;
            }
          }
        } catch {}

        if (!stream) {
          const freshStream = await getCameraStreamWithTimeout(1400);
          if (freshStream) {
            if (cancelled) {
              freshStream.getTracks().forEach((t) => t.stop());
              return;
            }
            stream = freshStream;
            ownedStreamRef.current = freshStream;
          }
        }

        if (cancelled) return;

        if (stream) {
          try {
            const vid = document.createElement('video');
            vid.srcObject = stream;
            vid.muted = true;
            vid.autoplay = true;
            vid.playsInline = true;
            await vid.play().catch(() => {});
            hiddenVideoRef.current = vid;
            console.info('[ADA LiveVision] WebRTC stream attached cleanly');
          } catch (err) {
            console.warn('[ADA LiveVision] Off-DOM video init fallback:', err);
            useBackendCam = true;
          }
        } else {
          useBackendCam = true;
          console.info('[ADA LiveVision] Switched to direct OpenCV hardware camera');
        }
      }

      const scanOnce = async () => {
        if (cancelled) return;

        let bodyPayload: Record<string, any> = { live: true };
        const sharedSnapshot = typeof (window as any).__adaCaptureCameraFrame === 'function'
          ? (window as any).__adaCaptureCameraFrame()
          : null;

        if (sharedSnapshot) {
          webrtcWaitCount = 0;
          bodyPayload = { image_base64: sharedSnapshot, live: true };
        } else if (!useBackendCam) {
          const dataUrl = hiddenVideoRef.current ? captureNonBlankFrame(hiddenVideoRef.current) : null;
          if (dataUrl) {
            webrtcWaitCount = 0;
            bodyPayload = { image_base64: dataUrl, live: true };
          } else {
            webrtcWaitCount += 1;
            if (webrtcWaitCount < 2) {
              if (!cancelled) timerId = setTimeout(scanOnce, 250);
              return;
            }
            // WebRTC camera didn't deliver frames — release owned stream & switch seamlessly to OpenCV backend
            useBackendCam = true;
            if (ownedStreamRef.current) {
              ownedStreamRef.current.getTracks().forEach((t) => t.stop());
              ownedStreamRef.current = null;
            }
            if (hiddenVideoRef.current) {
              hiddenVideoRef.current.srcObject = null;
              hiddenVideoRef.current = null;
            }
            console.info('[ADA LiveVision] Switched to OpenCV hardware camera after WebRTC warm wait');
          }
        }

        try {
          const res = await fetch('http://127.0.0.1:8000/api/vision/faces/identify', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(bodyPayload),
          });

          if (cancelled) return;
          if (res.ok) {
            const data = await res.json();
            const recognized: any[] = Array.isArray(data.recognized) ? data.recognized : [];
            if (recognized.length > 0) {
              missStreakRef.current = 0;
              const labels = recognized.map((r) => String(r.honorific || r.name || 'Guest'));
              setLiveRecognizedNames(labels);

              const nowMs = Date.now();
              const sortedKeys = recognized
                .map((r) => String(r.key || r.name || '').toLowerCase())
                .filter(Boolean)
                .sort();
              const sig = sortedKeys.join('|');

              const hasNewFace = sortedKeys.some((key) => {
                const prev = lastGreetedRef.current.get(key) || 0;
                return nowMs - prev > 25000;
              });
              const isGroupExpansion =
                sig !== lastSpokenSigRef.current &&
                sortedKeys.length > Math.max(1, lastLiveGreetCountRef.current);

              if ((hasNewFace || isGroupExpansion) && data.greeting) {
                const partialLiveUpgrade =
                  isAdaSpeaking() &&
                  sortedKeys.length > lastLiveGreetCountRef.current &&
                  lastLiveGreetCountRef.current > 0 &&
                  nowMs - lastLiveGreetAtRef.current < 6000;

                if (!isAdaSpeaking() || partialLiveUpgrade) {
                  console.info('[ADA LiveVision] Speaking greeting:', data.greeting);
                  speakResponse(data.greeting);
                  onGreetingRef.current?.(data.greeting);
                  sortedKeys.forEach((key) => lastGreetedRef.current.set(key, nowMs));
                  lastSpokenSigRef.current = sig;
                  lastLiveGreetAtRef.current = nowMs;
                  lastLiveGreetCountRef.current = sortedKeys.length;
                } else {
                  console.info('[ADA LiveVision] Waiting to speak (audio busy):', labels.join(', '));
                }
              }
            } else {
              setLiveRecognizedNames([]);
              missStreakRef.current += 1;
              // If everyone leaves the frame briefly (~2.5s), allow a fresh greeting on next arrival
              if (missStreakRef.current === 4) {
                lastGreetedRef.current.clear();
                lastSpokenSigRef.current = '';
                lastLiveGreetCountRef.current = 0;
              }
            }
          }
        } catch (err) {
          console.warn('[ADA LiveVision] Scan cycle warning:', err);
        }

        if (!cancelled) {
          timerId = setTimeout(scanOnce, 650);
        }
      };

      timerId = setTimeout(scanOnce, 180);
    };

    startHeadlessLiveVision();

    return () => {
      cancelled = true;
      if (timerId) clearTimeout(timerId);
      setLiveRecognizedNames([]);
      if (ownedStreamRef.current) {
        ownedStreamRef.current.getTracks().forEach((t) => t.stop());
        ownedStreamRef.current = null;
      }
      if (hiddenVideoRef.current) {
        hiddenVideoRef.current.srcObject = null;
        hiddenVideoRef.current = null;
      }
      fetch('http://127.0.0.1:8000/api/vision/live/stop', { method: 'POST' }).catch(() => {});
    };
  }, [isOpen, setLiveRecognizedNames]);

  return null;
};
