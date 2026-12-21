import { create } from 'zustand';

export type Role = 'user' | 'assistant' | 'system';

export interface SpokenSegmentPayload {
  agent?: string;
  text: string;
}

export interface Message {
  id: string;
  role: Role;
  content: string;
  timestamp: number;
  spoken_segments?: SpokenSegmentPayload[];
}

export interface ExecutionStep {
  id: string;
  status: 'pending' | 'active' | 'completed' | 'error';
  description: string;
}

export interface IncomingMessagePayload {
  id: string;
  sender: string;
  platform: 'whatsapp' | 'telegram' | 'instagram' | 'sms' | 'gmail' | 'discord' | 'slack' | 'snapchat' | 'messenger' | 'app' | string;
  pkg?: string;
  thread_key?: string;
  message: string;
  messages?: string[];
  suggested_reply: string;
  timestamp: number;
  status?: string;
}

export interface PendingActionConfirm {
  confirmation_id: string;
  tier: string;
  prompt: string;
  preview?: { folder?: string; count?: number; sample?: string[]; summary?: string };
}

export type FocusMode = 'normal' | 'gaming' | 'deep_work';

export interface RepetitionSuggestionPayload {
  suggestion_id: string;
  pattern_type: string;
  title: string;
  message: string;
  app: string;
  url?: string;
  events_count: number;
}

export interface SkydiveStatusPayload {
  active: boolean;
  agent: string;
  mode: string;
  target_app?: string;
  last_action?: string;
  kill_switch_stopped?: boolean;
}

export type IslandState = 'idle' | 'listening' | 'voice-listening' | 'thinking' | 'executing' | 'browser' | 'desktop' | 'vision' | 'error';

interface NovaState {
  messages: Message[];
  executionTimeline: ExecutionStep[];
  islandState: IslandState;
  islandMessage: string;
  isStreaming: boolean;
  workspaceData: any;
  activeHeadsUp: IncomingMessagePayload | null;
  isHeadsUpOpen: boolean;
  notificationQueue: IncomingMessagePayload[];
  pendingConfirm: PendingActionConfirm | null;
  focusMode: FocusMode;
  proactiveSuggestion: RepetitionSuggestionPayload | null;
  skydiveStatus: SkydiveStatusPayload | null;

  // Actions
  setSkydiveStatus: (st: SkydiveStatusPayload | null) => void;
  setProactiveSuggestion: (sug: RepetitionSuggestionPayload | null) => void;
  setFocusMode: (mode: FocusMode) => void;
  setPendingConfirm: (conf: PendingActionConfirm | null) => void;
  setActiveHeadsUp: (headsUp: IncomingMessagePayload | null) => void;
  enqueueHeadsUp: (headsUp: IncomingMessagePayload) => void;
  setHeadsUpOpen: (open: boolean) => void;
  dismissHeadsUp: (id?: string) => void;
  clearNotifications: () => void;
  addMessage: (msg: Message) => void;
  updateLastMessage: (content: string) => void;
  replaceLastMessage: (content: string, spoken_segments?: SpokenSegmentPayload[]) => void;
  addExecutionStep: (step: ExecutionStep) => void;
  updateExecutionStep: (id: string, status: ExecutionStep['status']) => void;
  clearExecutionTimeline: () => void;
  setIslandState: (state: IslandState, message?: string) => void;
  setStreaming: (streaming: boolean) => void;
  setWorkspaceData: (data: any) => void;
}

export const useNovaStore = create<NovaState>((set) => ({
  messages: [],
  executionTimeline: [],
  islandState: 'idle',
  islandMessage: '',
  isStreaming: false,
  workspaceData: null,
  activeHeadsUp: null,
  isHeadsUpOpen: false,
  notificationQueue: [],
  pendingConfirm: null,
  focusMode: 'normal',
  proactiveSuggestion: null,
  skydiveStatus: null,

  setSkydiveStatus: (st) => set({ skydiveStatus: st }),
  setProactiveSuggestion: (sug) => set({ proactiveSuggestion: sug }),
  setFocusMode: (mode) => set({ focusMode: mode }),
  setPendingConfirm: (conf) => set({ pendingConfirm: conf }),

  setActiveHeadsUp: (headsUp) =>
    set({
      activeHeadsUp: headsUp,
      isHeadsUpOpen: false,
      notificationQueue: headsUp ? [headsUp] : [],
    }),

  enqueueHeadsUp: (headsUp) =>
    set((state) => {
      const existing = state.notificationQueue.find(
        (item) =>
          item.id === headsUp.id ||
          (Boolean(headsUp.thread_key) && item.thread_key === headsUp.thread_key)
      );
      const fallbackLines = existing?.messages && existing.messages.length > 0 ? existing.messages : undefined;
      const mergedPayload: IncomingMessagePayload =
        headsUp.messages && headsUp.messages.length > 0
          ? headsUp
          : fallbackLines
          ? { ...headsUp, messages: fallbackLines }
          : headsUp;
      const filtered = state.notificationQueue.filter(
        (item) =>
          item.id !== mergedPayload.id &&
          !(Boolean(mergedPayload.thread_key) && item.thread_key === mergedPayload.thread_key)
      );
      const nextQueue = [mergedPayload, ...filtered].slice(0, 25);
      return {
        activeHeadsUp: mergedPayload,
        notificationQueue: nextQueue,
        // Keep Dynamic Island minimized in pill mode; user opens explicitly on click
        isHeadsUpOpen: state.isHeadsUpOpen,
      };
    }),

  setHeadsUpOpen: (open) => set({ isHeadsUpOpen: open }),

  dismissHeadsUp: (id) =>
    set((state) => {
      const targetId = id || state.activeHeadsUp?.id;
      const remaining = targetId
        ? state.notificationQueue.filter((item) => item.id !== targetId)
        : [];
      return {
        notificationQueue: remaining,
        activeHeadsUp: remaining.length > 0 ? remaining[0] : null,
        isHeadsUpOpen: false,
      };
    }),

  clearNotifications: () =>
    set({
      notificationQueue: [],
      activeHeadsUp: null,
      isHeadsUpOpen: false,
    }),

  setWorkspaceData: (data) => set({ workspaceData: data }),

  addMessage: (msg) => set((state) => ({ messages: [...state.messages, msg] })),

  updateLastMessage: (content) => set((state) => {
    const msgs = [...state.messages];
    if (msgs.length > 0) {
      msgs[msgs.length - 1].content += content;
    }
    return { messages: msgs };
  }),

  replaceLastMessage: (content, spoken_segments) => set((state) => {
    const msgs = [...state.messages];
    if (msgs.length > 0) {
      msgs[msgs.length - 1] = {
        ...msgs[msgs.length - 1],
        content,
        ...(spoken_segments && spoken_segments.length > 0 ? { spoken_segments } : {}),
      };
    }
    return { messages: msgs };
  }),

  addExecutionStep: (step) => set((state) => ({
    executionTimeline: [...state.executionTimeline, step]
  })),

  updateExecutionStep: (id, status) => set((state) => ({
    executionTimeline: state.executionTimeline.map(step =>
      step.id === id ? { ...step, status } : step
    )
  })),

  clearExecutionTimeline: () => set({ executionTimeline: [] }),

  setIslandState: (state, message = '') => set({
    islandState: state,
    islandMessage: message
  }),

  setStreaming: (streaming) => set({ isStreaming: streaming }),
}));
