import React, { createContext, useContext, useEffect, useRef } from 'react';
import { useNovaStore } from '../store/useNovaStore';
import { useWidgetStore } from '../store/useWidgetStore';
import { stopAdaSpeaking } from '../hooks/useVoiceRecognition';

interface NovaWebSocketContextType {
  sendChat: (message: string) => void;
  sendAction: (action: string, payload?: any) => void;
}

const NovaWebSocketContext = createContext<NovaWebSocketContextType | null>(null);

export const useNovaWebSocket = () => {
  const context = useContext(NovaWebSocketContext);
  if (!context) {
    throw new Error('useNovaWebSocket must be used within a NovaWebSocketProvider');
  }
  return context;
};

export const NovaWebSocketProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const wsChat = useRef<WebSocket | null>(null);
  const wsEvents = useRef<WebSocket | null>(null);

  const {
    addMessage,
    replaceLastMessage,
    setIslandState,
    addExecutionStep,
    setStreaming,
    clearExecutionTimeline
  } = useNovaStore();

  const messageQueue = useRef<string[]>([]);

  useEffect(() => {
    let reconnectTimerChat: ReturnType<typeof setTimeout>;
    let reconnectTimerEvents: ReturnType<typeof setTimeout>;
    const isIslandWindow = typeof window !== 'undefined' && window.location.search.includes('island=true');

    const connectChat = () => {
      wsChat.current = new WebSocket(`ws://127.0.0.1:8000/ws/chat${isIslandWindow ? '?greeting=0' : ''}`);

      wsChat.current.onopen = () => {
        // Share live camera snapshot non-blockingly so backend startup & face commands never lock hardware webcam
        try {
          const capFn = (window as any).__adaCaptureCameraFrame;
          const snap = typeof capFn === 'function' ? capFn() : null;
          if (snap) {
            fetch('http://127.0.0.1:8000/api/vision/camera-frame', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ image_base64: snap })
            }).catch(() => {});
          }
        } catch {}

        while(messageQueue.current.length > 0) {
          const msg = messageQueue.current.shift();
          if (msg) wsChat.current?.send(msg);
        }
      };

      wsChat.current.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data);
          const { messages } = useNovaStore.getState();

          if (data.type === 'message_user') {
            if (data.message) {
              addMessage({
                id: data.message.id || Date.now().toString(),
                role: 'user',
                content: data.message.content || '',
                timestamp: data.message.timestamp || Date.now()
              });
            }
            return;
          }

          if (data.type === 'message_chunk' || data.type === 'message_complete') {
            // Never overwrite existing conversation with a reconnect greeting
            if (data.is_greeting) {
              if (messages.length === 0) {
                addMessage({
                  id: data.message?.id || Date.now().toString(),
                  role: 'assistant',
                  content: data.message?.content || '',
                  timestamp: Date.now()
                });
              }
              return;
            }

            if (messages.length === 0) {
              addMessage({
                id: data.message?.id || Date.now().toString(),
                role: data.message?.role || 'assistant',
                content: data.message?.content || '',
                timestamp: Date.now(),
                spoken_segments: data.message?.spoken_segments,
              });
            } else {
              const lastMsg = messages[messages.length - 1];
              if (lastMsg && lastMsg.role === 'assistant') {
                replaceLastMessage(data.message?.content || '', data.message?.spoken_segments);
              } else {
                addMessage({
                  id: data.message?.id || Date.now().toString(),
                  role: data.message?.role || 'assistant',
                  content: data.message?.content || '',
                  timestamp: Date.now(),
                  spoken_segments: data.message?.spoken_segments,
                });
              }
            }

            if (data.type === 'message_complete') {
              setStreaming(false);
              setIslandState('idle');
            }
          }
        } catch (e) {
          console.error("Failed to parse chat message", e);
        }
      };

      wsChat.current.onclose = () => {
        reconnectTimerChat = setTimeout(connectChat, 1000);
      };
    };

    const connectEvents = () => {
      wsEvents.current = new WebSocket('ws://127.0.0.1:8000/ws/events');

      wsEvents.current.onmessage = (event) => {
        const data = JSON.parse(event.data);

        switch(data.type) {
          case 'INCOMING_MESSAGE':
            if (data.payload) {
              // Keep Dynamic Island minimized (show source app icon pill instead of forcing popup window)
              useNovaStore.getState().enqueueHeadsUp(data.payload);
            }
            break;
          case 'MESSAGE_REPLIED':
          case 'MESSAGE_DISMISSED':
            if (data.payload?.clear_all) {
              useNovaStore.getState().clearNotifications();
            } else {
              useNovaStore.getState().dismissHeadsUp(data.payload?.id);
            }
            break;
          case 'ACTION_CONFIRM_REQUIRED':
            if (data.payload) {
              useNovaStore.getState().setPendingConfirm(data.payload);
            }
            break;
          case 'ACTION_UNDONE':
            useNovaStore.getState().setPendingConfirm(null);
            if (data.payload?.message) {
              setIslandState('idle', data.payload.message);
            }
            break;
          case 'REPETITIVE_TASK_DETECTED':
            if (data.payload) {
              useNovaStore.getState().setProactiveSuggestion(data.payload);
            }
            break;
          case 'SKYDIVE_STATUS':
            if (data.payload) {
              useNovaStore.getState().setSkydiveStatus(data.payload);
            }
            break;
          case 'WAKE_WORD_BARGE_IN':
            stopAdaSpeaking();
            setIslandState('voice-listening', 'Listening, Boss...');
            break;
          case 'FOCUS_SHIELD_CHANGED':
            if (data.payload?.mode) {
              const nextMode = data.payload.mode;
              useNovaStore.getState().setFocusMode(nextMode);
              if (nextMode === 'gaming') {
                // Conserve RTX 3050 GPU & camera resources automatically during fullscreen gaming
                useWidgetStore.getState().setHandGesturesEnabled(false);
                useWidgetStore.getState().setLiveVisionOpen(false);
              }
            }
            break;
          case 'WAKE_WORD_DETECTED':
            stopAdaSpeaking();
            try {
              if ((window as any).electronAPI?.setIslandExpanded) {
                (window as any).electronAPI.setIslandExpanded(true, 300);
              }
            } catch {}
            setIslandState('voice-listening', data.oral_response || (data.directive ? `Directive: ${data.directive}` : 'Yes, Boss?'));
            break;
          case 'WAKE_WORD_LISTENING':
            setIslandState('voice-listening', data.message || 'Listening to you, Boss...');
            break;
          case 'KERNEL_STARTED':
          case 'REQUEST_RECEIVED':
            setIslandState('thinking', 'Processing Request...');
            clearExecutionTimeline();
            break;
          case 'PLANNING_STARTED':
            setIslandState('thinking', 'Planning execution...');
            addExecutionStep({ id: Date.now().toString(), status: 'active', description: 'Planning execution' });
            break;
          case 'EXECUTION_STARTED':
            setIslandState('executing', 'Executing plan...');
            break;
          case 'STREAM_CHUNK':
            addExecutionStep({ id: Date.now().toString(), status: 'active', description: data.content });
            setIslandState('executing', data.content);

            if (data.content.toLowerCase().includes('browser')) {
               setIslandState('browser', data.content);
            } else if (data.content.toLowerCase().includes('desktop')) {
               setIslandState('desktop', data.content);
            } else if (data.content.toLowerCase().includes('vision')) {
               setIslandState('vision', data.content);
            }
            break;
          case 'PROVIDER_INVOKED':
            setIslandState('thinking', 'Generating answer...');
            setStreaming(true);
            break;
          case 'WORKSPACE_RENDER':
            useNovaStore.getState().setWorkspaceData(data.payload);
            break;
          case 'CAPTURE_CAMERA_FRAME':
            try {
              const capFn = (window as any).__adaCaptureCameraFrame;
              const snap = typeof capFn === 'function' ? capFn() : null;
              if (snap) {
                fetch('http://127.0.0.1:8000/api/vision/camera-frame', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ image_base64: snap })
                }).catch(() => {});
              }
            } catch {}
            break;
          case 'RESPONSE_COMPLETED':
            setIslandState('idle', '');
            break;
          case 'ERROR':
            setIslandState('error', data.payload || 'An error occurred');
            break;
        }
      };

      wsEvents.current.onclose = () => {
        reconnectTimerEvents = setTimeout(connectEvents, 1000);
      };
    };

    connectChat();
    connectEvents();

    return () => {
      clearTimeout(reconnectTimerChat);
      clearTimeout(reconnectTimerEvents);

      if (wsChat.current) {
        wsChat.current.onclose = null;
        wsChat.current.close();
      }
      if (wsEvents.current) {
        wsEvents.current.onclose = null;
        wsEvents.current.close();
      }
    };
  }, [addExecutionStep, addMessage, clearExecutionTimeline, replaceLastMessage, setIslandState, setStreaming]);

  const pushCameraFrameSnapshot = async (timeoutMs = 350) => {
    try {
      const capFn = (window as any).__adaCaptureCameraFrame;
      const snap = typeof capFn === 'function' ? capFn() : null;
      if (!snap) return;
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), timeoutMs);
      await fetch('http://127.0.0.1:8000/api/vision/camera-frame', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ image_base64: snap }),
        signal: ctrl.signal
      }).catch(() => {}).finally(() => clearTimeout(timer));
    } catch {}
  };

  const sendChat = async (message: string) => {
    await pushCameraFrameSnapshot(350);

    addMessage({
      id: Date.now().toString(),
      role: 'user',
      content: message,
      timestamp: Date.now()
    });

    // Add empty assistant message to stream into
    addMessage({
      id: (Date.now() + 1).toString(),
      role: 'assistant',
      content: '',
      timestamp: Date.now()
    });

    if (wsChat.current && wsChat.current.readyState === WebSocket.OPEN) {
      wsChat.current.send(message);
    } else {
      // If WS is still connecting, queue the message
      messageQueue.current.push(message);
    }
  };

  const sendAction = (action: string, payload?: any) => {
    if (wsEvents.current && wsEvents.current.readyState === WebSocket.OPEN) {
        wsEvents.current.send(JSON.stringify({ action, payload }));
    }
  };

  return (
    <NovaWebSocketContext.Provider value={{ sendChat, sendAction }}>
      {children}
    </NovaWebSocketContext.Provider>
  );
};
