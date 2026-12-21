const { app, BrowserWindow, globalShortcut, Tray, Menu, screen, ipcMain, session } = require('electron');
const path = require('path');
const http = require('http');
const fs = require('fs');
const { spawn } = require('child_process');
const logFilePath = path.join(__dirname, '../../electron_console.log');
function diskLog(tag, msg) {
  try {
    const line = `[${new Date().toISOString()}] [${tag}] ${typeof msg === 'object' ? JSON.stringify(msg) : msg}\n`;
    fs.appendFileSync(logFilePath, line);
  } catch {}
}

// Prevent EPIPE crashes when launched from detached or closed CLI pipes
if (process.stdout) {
  process.stdout.on('error', (err) => {
    if (err.code === 'EPIPE') return;
  });
}
if (process.stderr) {
  process.stderr.on('error', (err) => {
    if (err.code === 'EPIPE') return;
  });
}
process.on('uncaughtException', (err) => {
  if (err && err.code === 'EPIPE') return;
  console.error('[Electron Uncaught Exception]:', err);
  diskLog('UncaughtException', err && err.stack ? err.stack : err);
});
process.on('unhandledRejection', (reason) => {
  console.error('[Electron Unhandled Rejection]:', reason);
});

function safeLog(...args) {
  try {
    console.log(...args);
  } catch {}
}

let mainWindow = null;
let islandWindow = null;
let dockWindow = null;
const ENABLE_MODERN_DOCK = false; // Disabled for now per user request; re-enable next session
let tray = null;
let isQuitting = false;
let backendProcess = null;
let lastIslandToggle = 0;
let islandUserCenterX = null;
let islandUserY = 0;
let isIslandPinned = false;

const FRONTEND_URL = process.env.VITE_DEV_SERVER_URL || 'http://127.0.0.1:5173';
const BACKEND_URL = 'http://127.0.0.1:8000';

function checkBackendHealth(callback) {
  let finished = false;
  const done = (result) => {
    if (!finished) {
      finished = true;
      callback(result);
    }
  };

  const req = http.get(`${BACKEND_URL}/health`, (res) => {
    done(res.statusCode === 200);
    res.resume();
  });
  req.on('error', () => done(false));
  req.setTimeout(8000, () => {
    req.destroy();
    done(false);
  });
}

let isSpawningBackend = false;
let consecutiveHealthMisses = 0;
let hasSeenHealthyBackend = false;

function isPortListening(port, host = '127.0.0.1', cb) {
  const net = require('net');
  const sock = new net.Socket();
  let settled = false;
  const finish = (open) => {
    if (settled) return;
    settled = true;
    try { sock.destroy(); } catch {}
    cb(open);
  };
  sock.setTimeout(1200);
  sock.once('connect', () => finish(true));
  sock.once('timeout', () => finish(false));
  sock.once('error', () => finish(false));
  sock.connect(port, host);
}

function ensureBackendRunning() {
  if (isSpawningBackend) return;
  checkBackendHealth((running) => {
    if (!running) {
      consecutiveHealthMisses += 1;
      if (hasSeenHealthyBackend && consecutiveHealthMisses < 3) return;
      if (isSpawningBackend) return;
      isPortListening(8000, '127.0.0.1', (portOpen) => {
        if (portOpen) {
          // Port 8000 is already bound/starting; avoid spawning duplicate uvicorn instance on 0.0.0.0:8000
          return;
        }
        if (isSpawningBackend) return;
        consecutiveHealthMisses = 0;
        isSpawningBackend = true;
        console.log('[Electron] Backend not detected on :8000. Spawning Python backend daemon (silent)...');
        const projectRoot = path.resolve(__dirname, '../../');
        // Use pythonw.exe to guarantee no terminal or console window is ever spawned on Windows
        const pythonExe = path.join(projectRoot, 'backend', '.venv', 'Scripts', 'pythonw.exe');

        try {
          const logPath = path.join(projectRoot, 'backend_daemon.log');
          let outLog = 'ignore';
          try {
            outLog = fs.openSync(logPath, 'a');
          } catch {
            console.warn('[Electron] Could not open backend_daemon.log exclusively, proceeding with ignore.');
          }
          backendProcess = spawn(pythonExe, ['-m', 'uvicorn', 'backend.main:app', '--host', '0.0.0.0', '--port', '8000'], {
            cwd: projectRoot,
            detached: true,
            stdio: ['ignore', outLog, outLog],
            windowsHide: true
          });
          backendProcess.unref();
          console.log('[Electron] Backend daemon spawned silently with PID:', backendProcess.pid);
        } catch (err) {
          console.error('[Electron] Failed to auto-spawn backend:', err);
        } finally {
          setTimeout(() => { isSpawningBackend = false; }, 35000);
        }
      });
    } else {
      hasSeenHealthyBackend = true;
      consecutiveHealthMisses = 0;
    }
  });
}

const distIndex = path.join(__dirname, '../dist/index.html');
const hasDist = fs.existsSync(distIndex);

function loadWindowContent(targetWindow, queryParam = '') {
  const queryStr = queryParam ? (queryParam.startsWith('?') ? queryParam : `?${queryParam}`) : '';
  const devUrl = `${FRONTEND_URL}${queryStr}`;

  let handled = false;
  const loadFallback = () => {
    if (handled) return;
    handled = true;
    if (hasDist) {
      console.log(`[Electron] Dev server offline/timed out, loading pre-built bundle from ${distIndex}`);
      targetWindow.loadFile(distIndex, { search: queryParam.replace(/^\?/, '') });
    } else {
      targetWindow.loadURL(devUrl).catch(() => {});
    }
  };

  try {
    const req = http.get(FRONTEND_URL, (res) => {
      if (handled) return;
      handled = true;
      if (res.statusCode === 200) {
        targetWindow.loadURL(devUrl).catch(() => loadFallback());
      } else {
        loadFallback();
      }
      res.resume();
    });

    req.setTimeout(800, () => {
      req.destroy();
      loadFallback();
    });

    req.on('error', () => {
      loadFallback();
    });
  } catch {
    loadFallback();
  }
}

function showMainWindow() {
  if (mainWindow && !mainWindow.isDestroyed()) {
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.show();
    mainWindow.setAlwaysOnTop(true);
    mainWindow.focus();
    mainWindow.setAlwaysOnTop(false);
  }
}

function createMainWindow() {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 820,
    minWidth: 900,
    minHeight: 600,
    frame: false,
    title: 'NOVA AI - ADA',
    icon: path.join(__dirname, '../src-tauri/icons/icon.ico'),
    backgroundColor: '#020409',
    show: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      nodeIntegration: false,
      contextIsolation: true,
      backgroundThrottling: false
    }
  });

  loadWindowContent(mainWindow);

  mainWindow.webContents.on('did-finish-load', () => {
    console.log('[Electron] mainWindow did-finish-load! URL:', mainWindow.webContents.getURL());
    diskLog('MainLife', `did-finish-load: ${mainWindow.webContents.getURL()}`);
  });

  mainWindow.webContents.on('console-message', (_event, level, message, line, sourceId) => {
    console.log(`[MainWindow Console] (${level}) ${message} [${sourceId}:${line}]`);
    if (level >= 1 || /LiveVision|ADA Voice|Camera|getUserMedia|MediaDevices|Optics/i.test(String(message))) {
      diskLog('MainConsole', `(${level}) ${message} [${sourceId}:${line}]`);
    }
  });

  mainWindow.webContents.on('did-fail-load', (_event, errorCode, errorDescription) => {
    console.warn(`[Electron] mainWindow failed to load (${errorCode}: ${errorDescription})`);
    if (hasDist && !mainWindow.webContents.getURL().includes('index.html')) {
      console.log('[Electron] mainWindow fallback to pre-built dist/index.html');
      mainWindow.loadFile(distIndex);
    }
  });

  mainWindow.once('ready-to-show', () => {
    showMainWindow();
  });

  // Intercept Alt+Space and shortcuts inside MainWindow before Windows OS swallows them
  mainWindow.webContents.on('before-input-event', (event, input) => {
    if (input.type === 'keyDown') {
      if ((input.alt && (input.code === 'Space' || input.key === ' ')) ||
          (input.control && (input.code === 'Space' || input.key === ' ')) ||
          input.key === 'F2') {
        event.preventDefault();
        toggleIsland();
      }
    }
  });

  setTimeout(() => {
    if (mainWindow && !mainWindow.isDestroyed() && !mainWindow.isVisible()) {
      mainWindow.show();
      mainWindow.focus();
    }
  }, 1200);

  mainWindow.on('close', (event) => {
    if (!isQuitting) {
      event.preventDefault();
      mainWindow.hide();
    }
  });
}

function createIslandWindow() {
  const primaryDisplay = screen.getPrimaryDisplay();
  const { width: screenWidth } = primaryDisplay.workAreaSize;
  const islandWidth = 500;
  const islandHeight = 120;
  const islandX = Math.round((screenWidth - islandWidth) / 2);
  const islandY = 46;

  islandWindow = new BrowserWindow({
    width: islandWidth,
    height: islandHeight,
    x: islandX,
    y: islandY,
    frame: false,
    transparent: true,
    hasShadow: false,
    thickFrame: false,
    backgroundColor: '#00000000',
    alwaysOnTop: true,
    skipTaskbar: true,
    resizable: false,
    focusable: true,
    show: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      nodeIntegration: false,
      contextIsolation: true,
      backgroundThrottling: false
    }
  });

  islandWindow.setHasShadow(false);
  islandWindow.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  islandWindow.setAlwaysOnTop(true, 'screen-saver');
  islandWindow.setIgnoreMouseEvents(true, { forward: true });

  loadWindowContent(islandWindow, 'island=true');

  islandWindow.webContents.on('did-finish-load', () => {
    console.log('[Electron] islandWindow did-finish-load! URL:', islandWindow.webContents.getURL());
    diskLog('IslandLife', `did-finish-load: ${islandWindow.webContents.getURL()}`);

    setTimeout(() => {
      if (!islandWindow || islandWindow.isDestroyed()) return;
      islandWindow.webContents.executeJavaScript(`
        (() => {
          const root = document.getElementById('root');
          return {
            url: window.location.href,
            search: window.location.search,
            rootExists: !!root,
            rootHTML: root ? root.innerHTML.slice(0, 500) : 'NO_ROOT',
            bodyStyle: document.body.style.cssText,
            windowSize: { innerWidth: window.innerWidth, innerHeight: window.innerHeight }
          };
        })()
      `).then(res => {
        diskLog('IslandDOM', res);
      }).catch(err => {
        diskLog('IslandDOMError', err ? err.message : String(err));
      });
    }, 1200);
  });

  islandWindow.webContents.on('console-message', (_event, level, message, line, sourceId) => {
    console.log(`[IslandWindow Console] (${level}) ${message} [${sourceId}:${line}]`);
    diskLog('IslandConsole', `(${level}) ${message} [${sourceId}:${line}]`);
  });

  islandWindow.webContents.on('did-fail-load', (_event, errorCode, errorDescription) => {
    console.warn(`[Electron] islandWindow failed to load (${errorCode}: ${errorDescription})`);
    if (hasDist && !islandWindow.webContents.getURL().includes('index.html')) {
      console.log('[Electron] islandWindow fallback to pre-built dist/index.html');
      islandWindow.loadFile(distIndex, { search: 'island=true' });
    }
  });

  // Intercept Escape and Alt+Space inside island
  islandWindow.webContents.on('before-input-event', (event, input) => {
    if (input.type === 'keyDown') {
      if (input.key === 'Escape' || (input.alt && (input.code === 'Space' || input.key === ' '))) {
        event.preventDefault();
        islandWindow.webContents.send('shortcut-triggered', 'collapse');
      }
    }
  });

  // User drags are tracked directly in ipcMain 'island-move' and 'island-reset-position'

  // Auto-collapse when clicking outside the Island (guarded against focus switch blurs & pin mode)
  islandWindow.on('blur', () => {
    if (islandWindow && !islandWindow.isDestroyed()) {
      try {
        islandWindow.setIgnoreMouseEvents(true, { forward: true });
      } catch {}
    }
    if (isIslandPinned) return;
    if (Date.now() - lastIslandToggle < 500) return;
    if (islandWindow && !islandWindow.isDestroyed()) {
      islandWindow.webContents.send('shortcut-triggered', 'collapse');
    }
  });

  islandWindow.once('ready-to-show', () => {
    islandWindow.show();
    try {
      islandWindow.setIgnoreMouseEvents(true, { forward: true });
    } catch {}
  });

  setTimeout(() => {
    if (islandWindow && !islandWindow.isDestroyed() && !islandWindow.isVisible()) {
      islandWindow.show();
    }
  }, 1200);

  // Anti-Minimize Protection: Dynamic Island is an ambient desktop layer.
  // If Windows attempts to minimize it (e.g. Win+D), immediately restore it.
  islandWindow.on('minimize', (event) => {
    event.preventDefault();
    setTimeout(() => {
      if (islandWindow && !islandWindow.isDestroyed()) {
        islandWindow.restore();
        islandWindow.setAlwaysOnTop(true, isIslandPinned ? 'screen-saver' : 'floating');
        islandWindow.show();
      }
    }, 15);
  });
}

function createTray() {
  const iconPath = path.join(__dirname, '../src-tauri/icons/icon.ico');
  tray = new Tray(iconPath);
  tray.setToolTip('ADA - Autonomous Digital Assistant');

  const contextMenu = Menu.buildFromTemplate([
    {
      label: 'Open NOVA AI Dashboard (Ctrl+Shift+Space)',
      click: () => {
        showMainWindow();
      }
    },
    {
      label: 'Toggle Dynamic Island (Alt+Space / F2)',
      click: () => {
        toggleIsland();
      }
    },
    { type: 'separator' },
    {
      label: 'Organize Downloads Folder',
      click: () => {
        triggerOrganizeDownloads();
      }
    },
    { type: 'separator' },
    {
      label: 'Quit ADA',
      click: () => {
        isQuitting = true;
        app.quit();
      }
    }
  ]);

  tray.setContextMenu(contextMenu);
  tray.on('double-click', () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      if (mainWindow.isVisible()) {
        mainWindow.hide();
      } else {
        showMainWindow();
      }
    }
  });
}

function toggleIsland() {
  try {
    if (!islandWindow || islandWindow.isDestroyed()) return;
    lastIslandToggle = Date.now();
    if (islandWindow.isMinimized()) {
      islandWindow.restore();
    }
    if (!islandWindow.isVisible()) {
      islandWindow.show();
    }
    islandWindow.setAlwaysOnTop(true, isIslandPinned ? 'screen-saver' : 'floating');
    islandWindow.focus();
    if (islandWindow.webContents && !islandWindow.webContents.isDestroyed()) {
      islandWindow.webContents.send('shortcut-triggered', 'toggle');
    }
  } catch (err) {
    safeLog('[Electron] toggleIsland notice:', err);
  }
}

function triggerOrganizeDownloads() {
  const postData = JSON.stringify({ content: 'organize my downloads folder' });
  const req = http.request(
    `${BACKEND_URL}/chat`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Content-Length': Buffer.byteLength(postData)
      }
    },
    (res) => {
      let data = '';
      res.on('data', (chunk) => (data += chunk));
      res.on('end', () => {
        safeLog('[Tray] Organized Downloads response:', data);
      });
    }
  );
  req.on('error', (e) => safeLog('[Tray] Failed to request organize downloads:', e));
  req.write(postData);
  req.end();
}

function registerShortcuts() {
  globalShortcut.unregisterAll();

  // Multi-layer reliable hotkeys for Dynamic Island
  const islandKeys = [
    'Alt+Space',
    'CommandOrControl+Space',
    'CommandOrControl+Alt+Space',
    'Alt+I',
    'F2'
  ];

  islandKeys.forEach((key) => {
    try {
      const reg = globalShortcut.register(key, () => {
        safeLog(`[Shortcut] Triggered: ${key}`);
        toggleIsland();
      });
      safeLog(`[Shortcut] Registered ${key}:`, reg);
    } catch (err) {
      safeLog(`[Shortcut] Failed to register ${key}:`, err);
    }
  });

  // One-Hotkey Screen & Error Co-Pilot (Alt+E)
  try {
    const regErr = globalShortcut.register('Alt+E', () => {
      safeLog('[Shortcut] Triggered Error Co-Pilot: Alt+E');
      if (islandWindow && !islandWindow.isDestroyed()) {
        if (islandWindow.isMinimized()) islandWindow.restore();
        islandWindow.show();
        islandWindow.setAlwaysOnTop(true, isIslandPinned ? 'screen-saver' : 'floating');
        islandWindow.focus();
        islandWindow.webContents.send('shortcut-triggered', 'error-copilot');
      }
    });
    safeLog('[Shortcut] Registered Alt+E (Error Co-Pilot):', regErr);
  } catch (err) {
    safeLog('[Shortcut] Failed to register Alt+E:', err);
  }

  // Toggle Main Dashboard Window
  const mainKeys = [
    'CommandOrControl+Shift+Space',
    'Alt+D',
    'F9'
  ];

  mainKeys.forEach((key) => {
    try {
      const reg = globalShortcut.register(key, () => {
        if (mainWindow && !mainWindow.isDestroyed()) {
          if (mainWindow.isVisible()) {
            mainWindow.hide();
          } else {
            showMainWindow();
          }
        }
      });
      safeLog(`[Shortcut] Registered ${key}:`, reg);
    } catch (err) {
      safeLog(`[Shortcut] Failed to register ${key}:`, err);
    }
  });
}

// IPC listeners
ipcMain.on('island-set-visible', (_event, visible) => {
  if (!islandWindow || islandWindow.isDestroyed()) return;
  if (visible) {
    islandWindow.show();
  } else {
    islandWindow.hide();
  }
});

let collapseTimeout = null;

ipcMain.on('island-set-ignore-mouse', (_event, ignore) => {
  if (!islandWindow || islandWindow.isDestroyed()) return;
  try {
    islandWindow.setIgnoreMouseEvents(!!ignore, { forward: true });
  } catch {}
});

ipcMain.on('island-pin', (_event, pinned) => {
  isIslandPinned = !!pinned;
  console.log('[Electron] Dynamic Island pinned state:', isIslandPinned);
  if (islandWindow && !islandWindow.isDestroyed()) {
    islandWindow.setAlwaysOnTop(true, isIslandPinned ? 'screen-saver' : 'floating');
    if (isIslandPinned) {
      islandWindow.moveTop();
    }
  }
});

ipcMain.on('island-reset-position', () => {
  if (islandWindow && !islandWindow.isDestroyed()) {
    const primaryDisplay = screen.getPrimaryDisplay();
    const screenWidth = primaryDisplay.workAreaSize.width;
    const currentBounds = islandWindow.getBounds();
    islandUserCenterX = Math.round(screenWidth / 2);
    islandUserY = 0;
    const targetX = Math.round(islandUserCenterX - (currentBounds.width / 2));
    islandWindow.setPosition(targetX, 0);
  }
});

ipcMain.on('island-expand', (_event, expanded, customHeight) => {
  if (!islandWindow || islandWindow.isDestroyed()) return;
  const primaryDisplay = screen.getPrimaryDisplay();
  const screenWidth = primaryDisplay.workAreaSize.width;

  if (collapseTimeout) {
    clearTimeout(collapseTimeout);
    collapseTimeout = null;
  }

  const centerX = islandUserCenterX !== null ? islandUserCenterX : Math.round(screenWidth / 2);
  const currentY = islandUserY !== null ? islandUserY : 0;

  if (expanded) {
    const targetWidth = 616;
    const targetHeight = (customHeight || 510) + 78;
    const targetX = Math.round(centerX - (targetWidth / 2));
    islandWindow.setBounds({ x: targetX, y: currentY, width: targetWidth, height: targetHeight });
  } else {
    collapseTimeout = setTimeout(() => {
      if (islandWindow && !islandWindow.isDestroyed()) {
        const targetWidth = 500;
        const targetHeight = 120;
        const targetX = Math.round(centerX - (targetWidth / 2));
        islandWindow.setBounds({ x: targetX, y: currentY, width: targetWidth, height: targetHeight });
        try {
          islandWindow.setIgnoreMouseEvents(true, { forward: true });
        } catch {}
      }
    }, 205);
  }
});

ipcMain.on('island-move', (_event, dx, dy) => {
  if (islandWindow && !islandWindow.isDestroyed()) {
    const [x, y] = islandWindow.getPosition();
    const currentBounds = islandWindow.getBounds();
    const newX = Math.round(x + dx);
    const newY = Math.max(0, Math.round(y + dy));
    islandWindow.setPosition(newX, newY);
    islandUserCenterX = Math.round(newX + (currentBounds.width / 2));
    islandUserY = newY;
  }
});

function createDockWindow() {
  const primaryDisplay = screen.getPrimaryDisplay();
  const { width: screenWidth, height: screenHeight } = primaryDisplay.bounds;
  const dockHeight = 112;

  dockWindow = new BrowserWindow({
    width: screenWidth,
    height: dockHeight,
    x: 0,
    y: screenHeight - dockHeight,
    frame: false,
    transparent: true,
    hasShadow: false,
    thickFrame: false,
    backgroundColor: '#00000000',
    alwaysOnTop: true,
    skipTaskbar: true,
    resizable: false,
    focusable: false,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      nodeIntegration: false,
      contextIsolation: true,
      backgroundThrottling: false
    }
  });

  dockWindow.setHasShadow(false);
  dockWindow.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: false });
  dockWindow.setAlwaysOnTop(true, 'screen-saver');
  dockWindow.setIgnoreMouseEvents(true, { forward: true });

  loadWindowContent(dockWindow, 'dock=true');

  dockWindow.on('closed', () => {
    dockWindow = null;
  });
}

function restoreNativeTaskbarOnQuit() {
  try {
    const req = http.request(`${BACKEND_URL}/api/dock/restore-native`, { method: 'POST', timeout: 800 });
    req.on('error', () => {});
    req.end();
  } catch {}
}

ipcMain.on('dock-set-visible', (_event, visible) => {
  if (!ENABLE_MODERN_DOCK) return;
  if (!dockWindow || dockWindow.isDestroyed()) {
    if (visible) createDockWindow();
    else return;
  }
  if (visible) {
    if (!dockWindow.isVisible()) dockWindow.showInactive();
    try {
      const { width: sw, height: sh } = screen.getPrimaryDisplay().bounds;
      dockWindow.setBounds({ x: 0, y: sh - 112, width: sw, height: 112 });
      dockWindow.setAlwaysOnTop(true, 'screen-saver');
    } catch {}
  } else {
    dockWindow.hide();
  }
});

ipcMain.on('dock-set-ignore-mouse', (_event, ignore) => {
  if (dockWindow && !dockWindow.isDestroyed()) {
    try {
      dockWindow.setIgnoreMouseEvents(!!ignore, { forward: true });
    } catch {}
  }
});

ipcMain.on('dock-notify-changed', () => {
  if (dockWindow && !dockWindow.isDestroyed()) {
    try {
      dockWindow.webContents.send('dock-config-changed');
    } catch {}
  }
});

ipcMain.on('island-toggle', () => {
  toggleIsland();
});

ipcMain.on('main-show', () => {
  showMainWindow();
});

ipcMain.on('main-hide', () => {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.hide();
  }
});

ipcMain.on('main-minimize', () => {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.minimize();
  }
});

ipcMain.on('main-maximize', () => {
  if (mainWindow && !mainWindow.isDestroyed()) {
    if (mainWindow.isMaximized()) mainWindow.unmaximize();
    else mainWindow.maximize();
  }
});

ipcMain.on('main-close', () => {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.close();
  }
});

// App Lifecycle
const gotTheLock = app.requestSingleInstanceLock();
if (!gotTheLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    showMainWindow();
    if (islandWindow && !islandWindow.isDestroyed()) {
      toggleIsland();
    }
  });

  app.whenReady().then(() => {
    try {
      session.defaultSession.setPermissionCheckHandler((_wc, permission) => {
        if (['media', 'camera', 'microphone', 'mediaKeySystem'].includes(permission)) return true;
        return true;
      });
      session.defaultSession.setPermissionRequestHandler((_wc, permission, callback) => {
        if (['media', 'camera', 'microphone', 'mediaKeySystem'].includes(permission)) {
          callback(true);
          return;
        }
        callback(true);
      });
    } catch (e) {
      diskLog('PermissionSetupErr', e && e.message ? e.message : String(e));
    }
    ensureBackendRunning();
    createMainWindow();
    createIslandWindow();
    if (ENABLE_MODERN_DOCK) createDockWindow();
    createTray();
    registerShortcuts();

    // Ambient Watchdog: keeps backend daemon alive & ensures Island never stays hidden or minimized
    setInterval(() => {
      ensureBackendRunning();
      if (islandWindow && !islandWindow.isDestroyed()) {
        if (islandWindow.isMinimized()) {
          islandWindow.restore();
          islandWindow.setAlwaysOnTop(true, isIslandPinned ? 'screen-saver' : 'floating');
          islandWindow.show();
        }
      }
    }, 5000);

    app.on('activate', () => {
      if (BrowserWindow.getAllWindows().length === 0) {
        createMainWindow();
        createIslandWindow();
      }
    });
  });

  app.on('will-quit', () => {
    globalShortcut.unregisterAll();
    restoreNativeTaskbarOnQuit();
  });
}
