const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('electronAPI', {
  setIslandVisible: (visible) => ipcRenderer.send('island-set-visible', visible),
  setIslandExpanded: (expanded, height) => ipcRenderer.send('island-expand', expanded, height),
  setIslandPinned: (pinned) => ipcRenderer.send('island-pin', pinned),
  setIslandIgnoreMouse: (ignore) => ipcRenderer.send('island-set-ignore-mouse', !!ignore),
  resetIslandPosition: () => ipcRenderer.send('island-reset-position'),
  moveIsland: (dx, dy) => ipcRenderer.send('island-move', dx, dy),
  showMainWindow: () => ipcRenderer.send('main-show'),
  hideMainWindow: () => ipcRenderer.send('main-hide'),
  minimizeWindow: () => ipcRenderer.send('main-minimize'),
  maximizeWindow: () => ipcRenderer.send('main-maximize'),
  closeWindow: () => ipcRenderer.send('main-close'),
  toggleIsland: () => ipcRenderer.send('island-toggle'),
  onShortcutTriggered: (callback) => {
    const handler = (_event, value) => {
      try {
        callback(value);
      } catch {}
    };
    ipcRenderer.on('shortcut-triggered', handler);
    return () => {
      try {
        ipcRenderer.removeListener('shortcut-triggered', handler);
      } catch {}
    };
  }
});
