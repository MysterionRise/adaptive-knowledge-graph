/**
 * Global application state using Zustand.
 *
 * Used for cross-page communication and shared state: the current subject (remembered in
 * localStorage), graph highlights sent from the chat, and the mastery of this browser's learner
 * (`learner-id.ts`), as the backend reports it. The chat's conversations live in a second store,
 * `useChatStore`, kept in sessionStorage for the browser tab.
 */

import { create } from 'zustand';
import {
  createJSONStorage,
  persist,
  type PersistStorage,
  type StorageValue,
} from 'zustand/middleware';
import { apiClient } from './api-client';
import { describeError } from './api-errors';
import {
  initialMastery,
  isMasteryBand,
  storedMasteryOf,
  type ConceptMastery,
} from './mastery';
import type {
  KGExpansionStatus,
  MasteryUpdateResponse,
  QuestionResponse,
  Source,
  SubjectTheme,
} from './types';

export const DEFAULT_SUBJECT = 'us_history';

/** localStorage key of the persisted preferences (the current subject). */
export const PREFERENCES_STORAGE_KEY = 'akg-preferences';

// Same format as the backend's subject IDs; anything else in storage is ignored.
const SUBJECT_ID_PATTERN = /^[a-z][a-z0-9_]{0,31}$/;

interface AppState {
  // Subject state (persisted)
  currentSubject: string;
  setCurrentSubject: (subjectId: string) => void;
  subjectTheme: SubjectTheme | null;
  loadSubjectTheme: (subjectId: string) => Promise<void>;

  // Highlighted concepts (from chat to graph)
  highlightedConcepts: string[];
  setHighlightedConcepts: (concepts: string[]) => void;
  clearHighlightedConcepts: () => void;

  // Last query text (for context)
  lastQuery: string | null;
  setLastQuery: (query: string | null) => void;

  // Mastery tracking: the backend's records (level, answers, band), never a local estimate
  masteryMap: Record<string, ConceptMastery>;
  /** Record an answer; the concept's record changes when the backend has answered. */
  updateMastery: (conceptName: string, correct: boolean) => void;

  // Backend sync functions
  /**
   * Send an answer and keep the record the backend returns, unless the record already holds
   * the newer reply to a later answer. A failed request leaves the record as it was and
   * resolves to null (the reason is in `lastSyncError`).
   */
  syncMasteryToBackend: (concept: string, correct: boolean) => Promise<MasteryUpdateResponse | null>;
  loadMasteryFromBackend: () => Promise<void>;
  /** Reset the learner profile. Rejects with the API error when the backend reset fails. */
  resetMasteryOnBackend: () => Promise<void>;

  // Backend sync state
  isSyncing: boolean;
  /** Message of the last failed profile load or mastery sync (null after a success). */
  lastSyncError: string | null;
}

type PersistedState = Pick<AppState, 'currentSubject'>;

/**
 * Answers are numbered in the order they are given, and each concept remembers the answer whose
 * reply its record holds. Replies to two answers on one concept can arrive out of order: a reply
 * is dropped when the record already holds the reply to a later answer that counts more
 * answers, so the record never goes back to an older one. A reply with fewer answers to a later
 * answer is kept: the learner was reset meanwhile, e.g. in another tab.
 *
 * A profile load follows the same rule: a concept keeps the record from the reply to an answer
 * given after the profile was requested, unless the profile counts more answers. A reset done
 * here clears the records, and the replies to requests sent before it finished (answers and
 * profile loads) are dropped, since they may count answers from before the reset.
 */
let answersGiven = 0;
const recordedAnswers = new Map<string, { answer: number; attempts: number }>();
let resetsDone = 0;

export const useAppStore = create<AppState>()(
  persist(
    (set, get) => ({
      // Subject state
      currentSubject: DEFAULT_SUBJECT,
      setCurrentSubject: (subjectId) => {
        if (subjectId === get().currentSubject) return;
        // Highlights and the last query belong to the previous subject's graph.
        set({ currentSubject: subjectId, highlightedConcepts: [], lastQuery: null });
      },
      subjectTheme: null,
      loadSubjectTheme: async (subjectId) => {
        try {
          const theme = await apiClient.getSubjectTheme(subjectId);
          // Ignore a late response for a subject that is no longer selected.
          if (get().currentSubject === subjectId) set({ subjectTheme: theme });
        } catch (error) {
          // The default colours are used; nothing to show to the user.
          console.warn(`Could not load the theme of subject "${subjectId}": ${describeError(error)}`);
        }
      },

      // Highlighted concepts
      highlightedConcepts: [],
      setHighlightedConcepts: (concepts) => set({ highlightedConcepts: concepts }),
      clearHighlightedConcepts: () => set({ highlightedConcepts: [] }),

      // Last query
      lastQuery: null,
      setLastQuery: (query) => set({ lastQuery: query }),

      // Mastery tracking
      masteryMap: {},

      updateMastery: (conceptName, correct) => {
        // No local estimate in the meantime: the backend's update (BKT) is the only one, so the
        // interface never shows a level the backend did not compute (fire and forget; failures
        // end up in lastSyncError).
        void get().syncMasteryToBackend(conceptName, correct);
      },

      // Backend sync functions
      syncMasteryToBackend: async (concept, correct) => {
        set({ isSyncing: true, lastSyncError: null });
        const answer = ++answersGiven;
        const resets = resetsDone;

        try {
          const data = await apiClient.updateStudentMastery(concept, correct);
          if (resets !== resetsDone) {
            // The learner was reset while the answer was on its way: keep the cleared records
            set({ isSyncing: false });
            return data;
          }
          const recorded = recordedAnswers.get(concept);
          if (recorded && recorded.answer > answer && recorded.attempts > data.total_attempts) {
            // The reply to a later answer arrived first: keep its newer record
            set({ isSyncing: false });
            return data;
          }
          recordedAnswers.set(concept, { answer, attempts: data.total_attempts });

          const current = storedMasteryOf(get().masteryMap, concept) ?? initialMastery(concept);
          // An API from before #350 sends neither the count nor the band: count here, and band
          // by the same rule (`masteryBand`)
          const correctAttempts =
            data.correct_attempts ?? current.correctAttempts + Number(correct);

          set({
            masteryMap: {
              ...get().masteryMap,
              [concept]: {
                conceptName: concept,
                masteryLevel: data.new_mastery,
                attempts: data.total_attempts,
                correctAttempts,
                ...(isMasteryBand(data.mastery_band) && { band: data.mastery_band }),
                lastAssessed: new Date().toISOString(),
              },
            },
            isSyncing: false,
          });

          return data;
        } catch (error) {
          set({ isSyncing: false, lastSyncError: describeError(error) });
          return null;
        }
      },

      loadMasteryFromBackend: async () => {
        set({ isSyncing: true, lastSyncError: null });
        const answersBefore = answersGiven;
        const resets = resetsDone;

        try {
          const data = await apiClient.getStudentProfile();
          if (resets !== resetsDone) {
            // The learner was reset while the profile was on its way: keep the cleared records
            set({ isSyncing: false });
            return;
          }

          // Convert backend format to local format. An API from before #350 sends only the
          // levels: those concepts get no answers, so none of them counts as mastered.
          const masteryMap: Record<string, ConceptMastery> = {};
          for (const [concept, level] of Object.entries(data.mastery_levels)) {
            masteryMap[concept] = {
              ...initialMastery(concept),
              masteryLevel: level,
              lastAssessed: data.updated_at,
            };
          }
          for (const [concept, progress] of Object.entries(data.concepts ?? {})) {
            masteryMap[concept] = {
              conceptName: concept,
              masteryLevel: progress.mastery_level,
              attempts: progress.attempts,
              correctAttempts: progress.correct_attempts,
              ...(isMasteryBand(progress.mastery_band) && { band: progress.mastery_band }),
              lastAssessed: data.updated_at,
            };
          }

          // The backend may have read the profile before an answer given since it was
          // requested: that answer's record stays, unless the profile counts more answers
          const current = get().masteryMap;
          for (const [concept, recorded] of recordedAnswers) {
            const kept = storedMasteryOf(current, concept);
            const loaded = storedMasteryOf(masteryMap, concept);
            if (
              kept &&
              recorded.answer > answersBefore &&
              recorded.attempts > (loaded?.attempts ?? 0)
            ) {
              masteryMap[concept] = kept;
            }
          }

          set({ masteryMap, isSyncing: false });
        } catch (error) {
          set({ isSyncing: false, lastSyncError: describeError(error) });
        }
      },

      resetMasteryOnBackend: async () => {
        set({ isSyncing: true });

        try {
          await apiClient.resetStudentProfile();
          // Clear local state only once the backend profile is reset; replies to requests sent
          // before now are dropped when they arrive
          resetsDone += 1;
          recordedAnswers.clear();
          set({ masteryMap: {}, isSyncing: false, lastSyncError: null });
        } catch (error) {
          set({ isSyncing: false });
          throw error;
        }
      },

      // Backend sync state
      isSyncing: false,
      lastSyncError: null,
    }),
    {
      name: PREFERENCES_STORAGE_KEY,
      // `window` is undefined during server rendering, which disables persistence there.
      storage: createJSONStorage(() => window.localStorage),
      partialize: (state): PersistedState => ({ currentSubject: state.currentSubject }),
      merge: (persisted, current) => {
        const subject = (persisted as Partial<PersistedState> | undefined)?.currentSubject;
        return typeof subject === 'string' && SUBJECT_ID_PATTERN.test(subject)
          ? { ...current, currentSubject: subject }
          : current;
      },
    }
  )
);

// ---------------------------------------------------------------------------
// Chat conversations, kept per subject for the browser tab
// ---------------------------------------------------------------------------

/** sessionStorage key of the chat conversations. */
export const CHAT_STORAGE_KEY = 'akg-chat';

/** Version of the stored shape. Stored data of another version is dropped, not migrated. */
export const CHAT_STORAGE_VERSION = 1;

/**
 * Messages stored per subject: the last 20 questions and their answers. sessionStorage holds
 * about 5 MB per site, shared by every subject, and the whole value is written again on each
 * streamed token. At this cap a subject with 2,500-character answers and five sources each
 * stores about 160 KB.
 */
export const MAX_STORED_MESSAGES = 40;

export interface ChatMessage {
  /** Unique within its subject's conversation. */
  id: number;
  role: 'user' | 'assistant';
  content: string;
  /** Assistant messages: the question they answer (used by Retry). */
  question?: string;
  /** Assistant messages: the complete answer's metadata, set when the stream finishes. */
  response?: QuestionResponse;
  isStreaming?: boolean;
  /** Why the answer failed. */
  error?: string;
  /** The stream stopped before the answer finished (the page was left or reloaded). */
  interrupted?: boolean;
}

interface ChatState {
  /** Conversations by subject ID. A subject without messages has no entry. */
  conversations: Record<string, ChatMessage[]>;
  /** Add a question and its empty, streaming answer; returns the answer's ID. */
  addExchange: (subject: string, question: string) => number;
  /** Replace a message of a subject's conversation (nothing happens when it is gone). */
  updateMessage: (
    subject: string,
    id: number,
    update: (message: ChatMessage) => ChatMessage
  ) => void;
  clearConversation: (subject: string) => void;
}

type PersistedChatState = Pick<ChatState, 'conversations'>;

const NO_MESSAGES: ChatMessage[] = [];

/** A subject's conversation. Only a subject's own key counts, so `constructor` has none. */
export function conversationOf(
  conversations: Record<string, ChatMessage[]>,
  subject: string
): ChatMessage[] {
  return Object.prototype.hasOwnProperty.call(conversations, subject)
    ? conversations[subject]
    : NO_MESSAGES;
}

/** The last messages up to the cap, starting with a question rather than an orphan answer. */
function storedTail<T extends { role?: unknown }>(messages: T[]): T[] {
  const tail = messages.slice(-MAX_STORED_MESSAGES);
  return tail[0]?.role === 'assistant' ? tail.slice(1) : tail;
}

// Checks for restored data, which may be malformed: anything that fails one is left out.
type UnknownRecord = Record<string, unknown>;
const isRecord = (value: unknown): value is UnknownRecord =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const isString = (value: unknown): value is string => typeof value === 'string';
const isNumber = (value: unknown): value is number =>
  typeof value === 'number' && Number.isFinite(value);
const isOptionalString = (value: unknown) => value === undefined || isString(value);
const isNullableString = (value: unknown) => value === null || isOptionalString(value);
const isOptionalBoolean = (value: unknown) => value === undefined || typeof value === 'boolean';
const isConceptList = (value: unknown) =>
  value === undefined || value === null || (Array.isArray(value) && value.every(isString));
const KG_EXPANSION_STATUSES: readonly unknown[] = [
  'ok',
  'empty',
  'failed',
  'disabled',
] satisfies KGExpansionStatus[];

const isSource = (value: unknown): value is Source =>
  isRecord(value) &&
  isString(value.text) &&
  isNullableString(value.module_title) &&
  isNullableString(value.chapter) &&
  isNullableString(value.section) &&
  (value.score === undefined || isNumber(value.score));

const isQuestionResponse = (value: unknown): value is QuestionResponse =>
  isRecord(value) &&
  isString(value.question) &&
  isString(value.answer) &&
  Array.isArray(value.sources) &&
  value.sources.every(isSource) &&
  isConceptList(value.expanded_concepts) &&
  isConceptList(value.related_concepts) &&
  (value.kg_expansion_status === undefined ||
    KG_EXPANSION_STATUSES.includes(value.kg_expansion_status)) &&
  isNumber(value.retrieved_count) &&
  (value.window_expanded_count === undefined ||
    value.window_expanded_count === null ||
    isNumber(value.window_expanded_count)) &&
  isString(value.model) &&
  isString(value.attribution);

const isStoredMessage = (value: unknown): value is Omit<ChatMessage, 'id'> =>
  isRecord(value) &&
  (value.role === 'user' || value.role === 'assistant') &&
  isString(value.content) &&
  isOptionalString(value.question) &&
  isOptionalString(value.error) &&
  isOptionalBoolean(value.isStreaming) &&
  isOptionalBoolean(value.interrupted) &&
  (value.response === undefined || isQuestionResponse(value.response));

/**
 * The conversations in stored data, without malformed subjects or messages. IDs are numbered
 * again, and an answer that was still streaming (the page was reloaded) becomes interrupted.
 */
function restoredConversations(stored: unknown): Record<string, ChatMessage[]> {
  const conversations = isRecord(stored) ? stored.conversations : undefined;
  const restored: Record<string, ChatMessage[]> = {};
  if (!isRecord(conversations)) return restored;

  for (const [subject, messages] of Object.entries(conversations)) {
    if (!SUBJECT_ID_PATTERN.test(subject) || !Array.isArray(messages)) continue;
    const kept = storedTail(messages.filter(isStoredMessage)).map(
      ({ role, content, question, response, error, isStreaming, interrupted }, index) => ({
        id: index + 1,
        role,
        content,
        ...(question !== undefined && { question }),
        ...(response !== undefined && { response }),
        ...(error !== undefined && { error }),
        ...((isStreaming || interrupted) && { interrupted: true }),
      })
    );
    if (kept.length > 0) restored[subject] = kept;
  }
  return restored;
}

/**
 * sessionStorage, or nothing: storage can be blocked (some private modes), full, or absent
 * (server rendering), and corrupt data reads as no data. The chat keeps working from memory,
 * and a reload brings back only what could be stored.
 */
const chatSessionStorage: PersistStorage<PersistedChatState> = {
  getItem: (name) => {
    try {
      const value = window.sessionStorage.getItem(name);
      // Checked by restoredConversations before use
      return value === null ? null : (JSON.parse(value) as StorageValue<PersistedChatState>);
    } catch {
      return null;
    }
  },
  setItem: (name, value) => {
    try {
      window.sessionStorage.setItem(name, JSON.stringify(value));
    } catch {
      // Full or blocked: keep the conversation in memory
    }
  },
  removeItem: (name) => {
    try {
      window.sessionStorage.removeItem(name);
    } catch {
      // Blocked: nothing was stored
    }
  },
};

/**
 * The chat's conversations, one per subject, kept in sessionStorage so that they survive
 * in-app navigation, Back and reloads in the same tab (#355).
 *
 * Stored conversations are not read when the store is created: the chat page calls
 * `useChatStore.persist.rehydrate()` in an effect, after its first render, so that render
 * matches the server-rendered page, which has no conversation.
 */
export const useChatStore = create<ChatState>()(
  persist(
    (set, get) => ({
      conversations: {},

      addExchange: (subject, question) => {
        const messages = conversationOf(get().conversations, subject);
        const lastId = messages.reduce((max, message) => Math.max(max, message.id), 0);
        const answerId = lastId + 2;
        set({
          conversations: {
            ...get().conversations,
            [subject]: [
              ...messages,
              { id: lastId + 1, role: 'user', content: question },
              { id: answerId, role: 'assistant', content: '', question, isStreaming: true },
            ],
          },
        });
        return answerId;
      },

      updateMessage: (subject, id, update) => {
        const messages = conversationOf(get().conversations, subject);
        if (!messages.some((message) => message.id === id)) return;
        set({
          conversations: {
            ...get().conversations,
            [subject]: messages.map((message) => (message.id === id ? update(message) : message)),
          },
        });
      },

      clearConversation: (subject) => {
        const conversations = { ...get().conversations };
        delete conversations[subject];
        set({ conversations });
      },
    }),
    {
      name: CHAT_STORAGE_KEY,
      storage: chatSessionStorage,
      version: CHAT_STORAGE_VERSION,
      skipHydration: true,
      partialize: (state): PersistedChatState => ({
        conversations: Object.fromEntries(
          Object.entries(state.conversations).map(([subject, messages]) => [
            subject,
            storedTail(messages),
          ])
        ),
      }),
      // Data stored by another version is dropped: a later change to the shape bumps the
      // version and can convert old data here.
      migrate: (): PersistedChatState => ({ conversations: {} }),
      merge: (persisted, current) => ({
        ...current,
        // A conversation already in memory is at least as new as its stored copy (a write
        // fails when storage is full), so stored ones only fill the other subjects.
        conversations: { ...restoredConversations(persisted), ...current.conversations },
      }),
    }
  )
);
