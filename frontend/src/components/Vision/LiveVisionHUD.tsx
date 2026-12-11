import React, { useEffect, useRef, useState } from 'react';
import { Camera, Minimize2, Maximize2, X, UserCheck } from 'lucide-react';
import { speakResponse, isAdaSpeaking } from '../../hooks/useVoiceRecognition';
import { useWidgetStore } from '../../store/useWidgetStore';
import { acquirePhysicalCameraStream, isVirtualOrPhoneCameraLabel } from '../../utils/camera';

interface LiveVisionHUDProps {
  isOpen: boolean;
  onClose?: () => void;
  onRecognizedGreeting?: (greeting: string) => void;
}

const getCameraStreamWithTimeout = async (
  timeoutMs = 3600,
  shouldCancel?: () => boolean,
): Promise<MediaStream | null> =>
  acquirePhysicalCameraStream({
    width: 1280,
    height: 720,
    timeoutMs,
    shouldCancel,
  });

const captureNonBlankFrame = (vid: HTMLVideoElement): string | null => {
  if (!vid || vid.readyState < 2 || !vid.videoWidth || !vid.videoHeight || vid.paused || vid.ended) {
    return null;
  }
  const canvas = document.createElement('canvas');
  const targetW = Math.min(vid.videoWidth, 640);
  const targetH = Math.max(1, Math.round((vid.videoHeight / vid.videoWidth) * targetW));
  canvas.width = targetW;
  canvas.height = targetH;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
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
 * Real-Time Camera & Face Recognition HUD Controller.
 * Uses Electron WebRTC when ready, falls back cleanly to warm backend OpenCV capture,
 * and shows a compact, minimizable corner camera status/preview card when enabled.
 */
export const LiveVisionHUD: React.FC<LiveVisionHUDProps> = ({ isOpen, onClose, onRecognizedGreeting }) => {
  const { setLiveRecognizedNames, liveRecognizedNames } = useWidgetStore();
  const ownedStreamRef = useRef<MediaStream | null>(null);
  const previewVideoRef = useRef<HTMLVideoElement | null>(null);
  const lastGreetedRef = useRef<Map<string, number>>(new Map());
  const lastSpokenSigRef = useRef<string>('');
  const lastLiveGreetAtRef = useRef<number>(0);
  const lastLiveGreetCountRef = useRef<number>(0);
  const missStreakRef = useRef<number>(0);
  const onGreetingRef = useRef(onRecognizedGreeting);

  const [camSource, setCamSource] = useState<'initializing' | 'webrtc' | 'opencv' | 'error'>('initializing');
  const [camNote, setCamNote] = useState<string>('Initializing webcam...');
  const [isMinimized, setIsMinimized] = useState(false);

  useEffect(() => {
    onGreetingRef.current = onRecognizedGreeting;
  }, [onRecognizedGreeting]);

  useEffect(() => {
    if (!isOpen) {
      setLiveRecognizedNames([]);
      setCamSource('initializing');
      setCamNote('Standby');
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
    setCamSource('initializing');
    setCamNote('Waking physical camera...');

    const sendStopBeacon = () => {
      try {
        navigator.sendBeacon('http://127.0.0.1:8000/api/vision/live/stop', '{}');
      } catch {}
    };
    window.addEventListener('beforeunload', sendStopBeacon);
    window.addEventListener('pagehide', sendStopBeacon);

    const startHeadlessLiveVision = async () => {
      console.info('[ADA LiveVision] Starting live camera recognition');

      // Release any stale OpenCV lock before requesting WebRTC access
      await fetch('http://127.0.0.1:8000/api/vision/live/stop', { method: 'POST' }).catch(() => {});
      if (cancelled) return;

      let stream: MediaStream | null = null;
      const capShared = (window as any).__adaCaptureCameraFrame;
      try {
        const getExisting = (window as any).__adaGetCameraStream;
        if (typeof getExisting === 'function') {
          const existing = getExisting();
          if (
            existing &&
            existing
              .getVideoTracks()
              .some((t: MediaStreamTrack) => t.readyState === 'live' && !isVirtualOrPhoneCameraLabel(t.label))
          ) {
            stream = existing;
          }
        }
      } catch {}

      if (!stream && (typeof capShared !== 'function' || !capShared())) {
        const freshStream = await getCameraStreamWithTimeout(3600, () => cancelled);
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
          if (previewVideoRef.current) {
            previewVideoRef.current.srcObject = stream;
            await previewVideoRef.current.play().catch(() => {});
          }
          setCamSource('webrtc');
          const trackLabel = stream.getVideoTracks()[0]?.label || 'WebRTC Camera';
          setCamNote(trackLabel);
          console.info('[ADA LiveVision] WebRTC stream attached cleanly:', trackLabel);
        } catch (err) {
          console.warn('[ADA LiveVision] Video attach fallback:', err);
          useBackendCam = true;
          setCamSource('opencv');
          setCamNote('OpenCV Hardware Fallback');
        }
      } else if (typeof capShared === 'function' && capShared()) {
        setCamSource('webrtc');
        setCamNote('Shared Gesture Camera');
      } else {
        useBackendCam = true;
        setCamSource('opencv');
        setCamNote('OpenCV Hardware Camera');
        console.info('[ADA LiveVision] Switched to direct OpenCV hardware camera');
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
          const dataUrl = previewVideoRef.current ? captureNonBlankFrame(previewVideoRef.current) : null;
          if (dataUrl) {
            webrtcWaitCount = 0;
            bodyPayload = { image_base64: dataUrl, live: true };
          } else {
            webrtcWaitCount += 1;
            if (webrtcWaitCount < 3) {
              if (!cancelled) timerId = setTimeout(scanOnce, 300);
              return;
            }
            // WebRTC camera didn't deliver non-blank frames — release owned stream & switch to OpenCV backend
            useBackendCam = true;
            setCamSource('opencv');
            setCamNote('OpenCV Hardware Camera');
            if (ownedStreamRef.current) {
              ownedStreamRef.current.getTracks().forEach((t) => t.stop());
              ownedStreamRef.current = null;
            }
            if (previewVideoRef.current) {
              previewVideoRef.current.srcObject = null;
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
            if (data.status === 'no_camera') {
              setCamSource('error');
              setCamNote('No camera frame (check shutter or permissions)');
            } else if (useBackendCam) {
              setCamSource('opencv');
              const dims = Array.isArray(data.frame_size) ? `${data.frame_size[0]}x${data.frame_size[1]}` : 'Active';
              setCamNote(`OpenCV Live (${dims})`);
            }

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

      timerId = setTimeout(scanOnce, 200);
    };

    startHeadlessLiveVision();

    return () => {
      cancelled = true;
      window.removeEventListener('beforeunload', sendStopBeacon);
      window.removeEventListener('pagehide', sendStopBeacon);
      if (timerId) clearTimeout(timerId);
      setLiveRecognizedNames([]);
      if (ownedStreamRef.current) {
        ownedStreamRef.current.getTracks().forEach((t) => t.stop());
        ownedStreamRef.current = null;
      }
      if (previewVideoRef.current) {
        previewVideoRef.current.srcObject = null;
      }
      fetch('http://127.0.0.1:8000/api/vision/live/stop', { method: 'POST' }).catch(() => {});
    };
  }, [isOpen, setLiveRecognizedNames]);

  if (!isOpen) return null;

  return (
    <div className="fixed bottom-24 right-5 z-30 pointer-events-auto select-none">
      <div className="w-64 rounded-2xl bg-[#040c1a]/92 border border-cyan-400/45 shadow-[0_8px_32px_rgba(0,0,0,0.65),0_0_20px_rgba(34,211,238,0.18)] backdrop-blur-2xl overflow-hidden">
        <div className="flex items-center justify-between px-3 py-2 border-b border-white/10">
          <div className="flex items-center gap-2 min-w-0">
            <span
              className={`w-2 h-2 rounded-full shrink-0 ${
                camSource === 'error'
                  ? 'bg-rose-400'
                  : camSource === 'initializing'
                  ? 'bg-amber-400 animate-pulse'
                  : 'bg-emerald-400 animate-pulse'
              }`}
            />
            <span className="text-[11px] font-bold tracking-wider text-cyan-200 uppercase truncate">
              Live Vision
            </span>
          </div>
          <div className="flex items-center gap-1 shrink-0">
            <button
              type="button"
              onClick={() => setIsMinimized((v) => !v)}
              title={isMinimized ? 'Show Camera Preview' : 'Minimize Preview'}
              className="p-1 rounded-md text-slate-300 hover:text-white hover:bg-white/10 cursor-pointer"
            >
              {isMinimized ? <Maximize2 className="w-3.5 h-3.5" /> : <Minimize2 className="w-3.5 h-3.5" />}
            </button>
            {onClose && (
              <button
                type="button"
                onClick={onClose}
                title="Close Live Vision"
                className="p-1 rounded-md text-slate-300 hover:text-rose-300 hover:bg-white/10 cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            )}
          </div>
        </div>

        <div
          className={
            isMinimized
              ? 'h-0 overflow-hidden'
              : 'relative w-full h-36 bg-black/80 flex items-center justify-center overflow-hidden'
          }
        >
          <video
            ref={previewVideoRef}
            muted
            autoPlay
            playsInline
            className={`w-full h-full object-cover scale-x-[-1] ${camSource === 'webrtc' ? 'block' : 'hidden'}`}
          />
          {camSource !== 'webrtc' && (
            <div className="flex flex-col items-center justify-center px-3 text-center gap-1.5">
              <Camera
                className={`w-6 h-6 ${
                  camSource === 'error' ? 'text-rose-400' : 'text-cyan-300 animate-pulse'
                }`}
              />
              <span className="text-[11px] font-medium text-slate-200">{camNote}</span>
            </div>
          )}
        </div>

        <div className="px-3 py-2 flex flex-wrap items-center justify-between gap-1.5 bg-black/40 text-[11px]">
          <span className="text-slate-300 truncate max-w-[140px]" title={camNote}>
            {camSource === 'webrtc' ? 'WebRTC' : camSource === 'opencv' ? 'OpenCV Cam' : camNote}
          </span>
          {liveRecognizedNames.length > 0 ? (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-500/20 border border-emerald-400/50 text-emerald-200 font-semibold">
              <UserCheck className="w-3 h-3" />
              {liveRecognizedNames.join(', ')}
            </span>
          ) : (
            <span className="text-slate-400">Scanning...</span>
          )}
        </div>
      </div>
    </div>
  );
};
