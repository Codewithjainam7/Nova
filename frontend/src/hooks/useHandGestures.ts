import { useEffect, useRef, useCallback } from 'react';
import { HandLandmarker, FilesetResolver } from '@mediapipe/tasks-vision';
import { acquirePhysicalCameraStream, isVirtualOrPhoneCameraLabel } from '../utils/camera';

interface GestureState {
  isActive: boolean;
  rotationX: number; // -1 to 1
  rotationY: number; // -1 to 1
  zoom: number; // relative scale
}

export const useHandGestures = () => {
  const gestureStateRef = useRef<GestureState>({
    isActive: false,
    rotationX: 0,
    rotationY: 0,
    zoom: 1
  });

  const videoRef = useRef<HTMLVideoElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const landmarkerRef = useRef<HandLandmarker | null>(null);
  const isRunningRef = useRef(false);
  const lastVideoTimeRef = useRef(-1);
  const camInitLockRef = useRef(false);
  const lastCamFailAtRef = useRef(0);

  const predict = useCallback(() => {
    const video = videoRef.current;
    const landmarker = landmarkerRef.current;

    if (!video || !landmarker || !isRunningRef.current) return;

    if (video.currentTime !== lastVideoTimeRef.current) {
      lastVideoTimeRef.current = video.currentTime;
      const results = landmarker.detectForVideo(video, performance.now());

      if (results.landmarks && results.landmarks.length > 0) {
        const hand = results.landmarks[0];

        // Index Finger Tip is 8, Thumb Tip is 4, Wrist is 0
        const indexTip = hand[8];
        const thumbTip = hand[4];
        const wrist = hand[0];

        // Calculate X/Y rotation based on hand position relative to center of screen (0.5, 0.5)
        // Mediapipe coordinates are 0-1 (top-left to bottom-right)
        const rotX = (wrist.x - 0.5) * 2; // -1 to 1
        const rotY = (wrist.y - 0.5) * 2; // -1 to 1

        // Calculate pinch distance (3D Euclidean distance)
        const dx = indexTip.x - thumbTip.x;
        const dy = indexTip.y - thumbTip.y;
        const dz = indexTip.z - thumbTip.z;
        const distance = Math.sqrt(dx*dx + dy*dy + dz*dz);

        // Map distance (roughly 0.02 to 0.2) to zoom level
        // Pinching (small distance) -> Zoom out
        // Spreading (large distance) -> Zoom in
        const rawZoom = Math.min(Math.max(distance * 5, 0.2), 2.0);

        gestureStateRef.current = {
          isActive: true,
          rotationX: -rotX, // Flip for mirroring
          rotationY: -rotY,
          zoom: rawZoom
        };
      } else {
        gestureStateRef.current.isActive = false;
      }
    }

    if (isRunningRef.current) {
      requestAnimationFrame(predict);
    }
  }, []);

  const stopCameraStream = useCallback(() => {
    isRunningRef.current = false;
    gestureStateRef.current.isActive = false;
    delete (window as any).__adaCaptureCameraFrame;
    delete (window as any).__adaGetCameraStream;
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
    if (videoRef.current) {
      videoRef.current.srcObject = null;
      videoRef.current = null;
    }
  }, []);

  const startCameraStream = useCallback(async () => {
    const now = Date.now();
    if (
      camInitLockRef.current ||
      streamRef.current ||
      !landmarkerRef.current ||
      document.hidden ||
      !document.hasFocus() ||
      now - lastCamFailAtRef.current < 2500
    ) {
      return;
    }
    camInitLockRef.current = true;
    try {
      // Release any open backend OpenCV capture handle before opening WebRTC camera
      await fetch('http://127.0.0.1:8000/api/vision/live/stop', { method: 'POST' }).catch(() => {});
      // Pin physical integrated/USB webcam cleanly; never open Windows Virtual Camera / Link to Windows
      const stream = await acquirePhysicalCameraStream({
        width: 1280,
        height: 720,
        timeoutMs: 3600,
        shouldCancel: () => document.hidden || !document.hasFocus() || !landmarkerRef.current,
      });
      if (!stream) {
        lastCamFailAtRef.current = Date.now();
        return;
      }
      const activeLabel = stream.getVideoTracks()[0]?.label || '';
      if (document.hidden || !document.hasFocus() || isVirtualOrPhoneCameraLabel(activeLabel)) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      lastCamFailAtRef.current = 0;
      streamRef.current = stream;
      (window as any).__adaGetCameraStream = () => stream;

      const video = document.createElement('video');
      video.srcObject = stream;
      video.muted = true;
      video.autoplay = true;
      video.playsInline = true;
      video.play().catch(() => {});
      videoRef.current = video;

      video.addEventListener('loadeddata', () => {
        if (streamRef.current !== stream) return;
        isRunningRef.current = true;
        (window as any).__adaCaptureCameraFrame = () => {
          try {
            const v = videoRef.current;
            if (!v || v.readyState < 2 || !v.videoWidth || v.paused || v.ended) return null;
            const canvas = document.createElement('canvas');
            canvas.width = v.videoWidth;
            canvas.height = v.videoHeight;
            const ctx = canvas.getContext('2d', { willReadFrequently: true });
            if (!ctx) return null;
            ctx.drawImage(v, 0, 0, canvas.width, canvas.height);
            // Sample center & corner patches so dim night rooms are accepted while unrendered all-zero frames are skipped
            const pw = Math.min(32, canvas.width);
            const ph = Math.min(32, canvas.height);
            const cx = Math.max(0, Math.floor((canvas.width - pw) / 2));
            const cy = Math.max(0, Math.floor((canvas.height - ph) / 2));
            let maxChannel = 0;
            for (const [sx, sy] of [[cx, cy], [0, 0]]) {
              const patch = ctx.getImageData(sx, sy, pw, ph).data;
              for (let i = 0; i < patch.length; i += 4) {
                const lum = patch[i] + patch[i + 1] + patch[i + 2];
                if (lum > maxChannel) maxChannel = lum;
              }
            }
            if (maxChannel < 3) return null;
            return canvas.toDataURL('image/jpeg', 0.88);
          } catch {
            return null;
          }
        };
        predict();
      });
    } catch (err) {
      console.error("Error acquiring camera for hand gestures:", err);
    } finally {
      camInitLockRef.current = false;
    }
  }, [predict]);

  const initVision = useCallback(async () => {
    try {
      const vision = await FilesetResolver.forVisionTasks(
        "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.3/wasm"
      );
      const landmarker = await HandLandmarker.createFromOptions(vision, {
        baseOptions: {
          modelAssetPath: "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task",
          delegate: "GPU"
        },
        runningMode: "VIDEO",
        numHands: 1,
        minHandDetectionConfidence: 0.5,
        minHandPresenceConfidence: 0.5,
        minTrackingConfidence: 0.5
      });
      landmarkerRef.current = landmarker;
      if (document.hasFocus() && !document.hidden) {
        await startCameraStream();
      }
    } catch (err) {
      console.error("Error initializing hand gestures:", err);
    }
  }, [startCameraStream]);

  useEffect(() => {
    initVision();

    let blurTimer: ReturnType<typeof setTimeout> | null = null;
    const handleVisibilityOrFocus = () => {
      if (blurTimer) {
        clearTimeout(blurTimer);
        blurTimer = null;
      }
      if (document.hidden || !document.hasFocus()) {
        // Release background webcam handle cleanly when user switches to Chrome/Meet or other video apps
        blurTimer = setTimeout(() => {
          if (document.hidden || !document.hasFocus()) {
            stopCameraStream();
          }
        }, 1200);
      } else {
        startCameraStream();
      }
    };

    document.addEventListener('visibilitychange', handleVisibilityOrFocus);
    window.addEventListener('blur', handleVisibilityOrFocus);
    window.addEventListener('focus', handleVisibilityOrFocus);

    return () => {
      if (blurTimer) clearTimeout(blurTimer);
      document.removeEventListener('visibilitychange', handleVisibilityOrFocus);
      window.removeEventListener('blur', handleVisibilityOrFocus);
      window.removeEventListener('focus', handleVisibilityOrFocus);
      stopCameraStream();
      if (landmarkerRef.current) {
        landmarkerRef.current.close();
        landmarkerRef.current = null;
      }
    };
  }, [initVision, startCameraStream, stopCameraStream]);

  return gestureStateRef;
};
