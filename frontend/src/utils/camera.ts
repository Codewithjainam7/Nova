const VIRTUAL_OR_PHONE_CAMERA_RE =
  /\b(windows virtual camera|virtual camera|virtual webcam|vcam|link to windows|phone link|cross device|droidcam|iriun|epoccam|ivcam|obs[\s-]*virtual|snap camera|manycam|splitcam|youcam|chromacam|reincubate)\b/i;

const PHYSICAL_CAMERA_RE =
  /\b(integrated|built-?in|internal|usb|webcam|hd camera|facecam|chicony|bison|realtek|sunplus|azurewave|logitech)\b|04f2:/i;

const IR_OR_DEPTH_CAMERA_RE = /\b(ir|infrared|depth|hello)\b/i;

export const isVirtualOrPhoneCameraLabel = (label?: string | null): boolean =>
  !!label && VIRTUAL_OR_PHONE_CAMERA_RE.test(label);

const scorePhysicalCamera = (dev: MediaDeviceInfo): number => {
  const label = dev.label || '';
  let score = 0;
  if (PHYSICAL_CAMERA_RE.test(label)) score += 100;
  if (IR_OR_DEPTH_CAMERA_RE.test(label) && !/\brgb\b/i.test(label)) score -= 40;
  try {
    const caps =
      typeof (dev as InputDeviceInfo).getCapabilities === 'function'
        ? (dev as InputDeviceInfo).getCapabilities()
        : null;
    if (caps?.facingMode?.includes('user')) score += 30;
    if ((caps?.width?.max ?? 0) >= 1280) score += 10;
  } catch {}
  return score;
};

const stopMediaStream = (stream: MediaStream | null | undefined) => {
  if (!stream) return;
  try {
    stream.getTracks().forEach((t) => {
      try {
        t.stop();
      } catch {}
    });
  } catch {}
};

const getUserMediaSafe = async (
  constraints: MediaStreamConstraints,
  timeoutMs?: number,
): Promise<MediaStream | null> => {
  if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
    return null;
  }
  let timedOut = false;
  const req = navigator.mediaDevices.getUserMedia(constraints).then((stream) => {
    if (timedOut) {
      stopMediaStream(stream);
      return null;
    }
    return stream;
  });

  if (!timeoutMs || timeoutMs <= 0) {
    return await req;
  }

  let timer: ReturnType<typeof setTimeout> | null = null;
  const timeoutPromise = new Promise<null>((resolve) => {
    timer = setTimeout(() => {
      timedOut = true;
      resolve(null);
    }, timeoutMs);
  });
  try {
    return await Promise.race([req, timeoutPromise]);
  } finally {
    if (timer) clearTimeout(timer);
  }
};

export interface PhysicalCameraOptions {
  width?: number;
  height?: number;
  timeoutMs?: number;
  shouldCancel?: () => boolean;
}

/**
 * Selects and opens a physical/integrated webcam while strictly excluding virtual and
 * phone-link cameras (such as Link to Windows / Phone Link Virtual Camera).
 */
export const acquirePhysicalCameraStream = async (
  options: PhysicalCameraOptions = {},
): Promise<MediaStream | null> => {
  const { width = 1280, height = 720, timeoutMs, shouldCancel } = options;
  if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
    return null;
  }
  if (shouldCancel?.()) return null;

  let videoDevices: MediaDeviceInfo[] = [];
  if (typeof navigator.mediaDevices.enumerateDevices === 'function') {
    try {
      videoDevices = (await navigator.mediaDevices.enumerateDevices()).filter(
        (d) => d.kind === 'videoinput',
      );
    } catch {}
  }
  if (shouldCancel?.()) return null;

  const hasLabels = videoDevices.some((d) => Boolean(d.label && d.label.trim()));
  if (hasLabels) {
    const physicalCandidates = videoDevices
      .filter((d) => d.deviceId && !isVirtualOrPhoneCameraLabel(d.label))
      .sort((a, b) => scorePhysicalCamera(b) - scorePhysicalCamera(a));

    if (physicalCandidates.length === 0) {
      console.info(
        '[ADA Camera] Only virtual/phone cameras detected; skipping to avoid triggering mobile camera popup.',
      );
      return null;
    }

    for (const candidate of physicalCandidates) {
      if (shouldCancel?.()) return null;
      try {
        const stream = await getUserMediaSafe(
          {
            video: {
              deviceId: { exact: candidate.deviceId },
              width: { ideal: width },
              height: { ideal: height },
            },
            audio: false,
          },
          timeoutMs,
        );
        if (!stream) continue;
        if (shouldCancel?.()) {
          stopMediaStream(stream);
          return null;
        }
        const activeLabel = stream.getVideoTracks()[0]?.label || candidate.label;
        if (isVirtualOrPhoneCameraLabel(activeLabel)) {
          stopMediaStream(stream);
          continue;
        }
        console.info(`[ADA Camera] Selected physical camera: ${activeLabel}`);
        return stream;
      } catch (err) {
        console.warn(`[ADA Camera] Failed opening ${candidate.label || candidate.deviceId}:`, err);
      }
    }
    return null;
  }

  // Fallback when labels are hidden prior to permissions: prefer devices advertising user facingMode first
  const userFacingCandidates = videoDevices.filter((d) => {
    try {
      const caps =
        typeof (d as InputDeviceInfo).getCapabilities === 'function'
          ? (d as InputDeviceInfo).getCapabilities()
          : null;
      return Boolean(d.deviceId && caps?.facingMode?.includes('user'));
    } catch {
      return false;
    }
  });

  for (const candidate of userFacingCandidates) {
    if (shouldCancel?.()) return null;
    try {
      const stream = await getUserMediaSafe(
        {
          video: {
            deviceId: { exact: candidate.deviceId },
            width: { ideal: width },
            height: { ideal: height },
          },
          audio: false,
        },
        timeoutMs,
      );
      if (!stream) continue;
      const activeLabel = stream.getVideoTracks()[0]?.label || '';
      if (shouldCancel?.() || isVirtualOrPhoneCameraLabel(activeLabel)) {
        stopMediaStream(stream);
        continue;
      }
      console.info(`[ADA Camera] Selected user-facing camera: ${activeLabel}`);
      return stream;
    } catch {}
  }

  if (shouldCancel?.()) return null;
  try {
    const stream = await getUserMediaSafe(
      {
        video: { width: { ideal: width }, height: { ideal: height }, facingMode: 'user' },
        audio: false,
      },
      timeoutMs,
    );
    if (!stream) return null;
    const activeLabel = stream.getVideoTracks()[0]?.label || '';
    if (shouldCancel?.() || isVirtualOrPhoneCameraLabel(activeLabel)) {
      console.info(`[ADA Camera] Released unwanted virtual/phone camera stream: ${activeLabel}`);
      stopMediaStream(stream);
      return null;
    }
    if (activeLabel) {
      console.info(`[ADA Camera] Selected camera: ${activeLabel}`);
    }
    return stream;
  } catch (err) {
    console.warn('[ADA Camera] getUserMedia failed:', err);
    return null;
  }
};
