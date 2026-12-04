import { masteryLevelOf } from '@/lib/mastery';
import {
  CHAT_STORAGE_KEY,
  CHAT_STORAGE_VERSION,
  MAX_STORED_MESSAGES,
  PREFERENCES_STORAGE_KEY,
  useAppStore,
  useChatStore,
  type ChatMessage,
} from '@/lib/store';
import { json, mockApi } from './helpers/mockApi';

// The store talks to the backend through the real API client, answered by the routed mock.
jest.mock('@/lib/api-client', () => {
  const actual = jest.requireActual('@/lib/api-client');
  return {
    ...actual,
    __esModule: true,
    apiClient: new actual.default('http://localhost:8000', {
      adapter: (config: unknown) => require('./helpers/mockApi').mockApi.adapter(config),
    }),
  };
});

const MASTERY = 'POST /api/v1/student/mastery';
const PROFILE = 'GET /api/v1/student/profile';
const RESET = 'POST /api/v1/student/reset';

const masteryReply = (concept: string, newMastery: number, totalAttempts = 1) =>
  json({
    concept,
    previous_mastery: 0.3,
    new_mastery: newMastery,
    target_difficulty: 'medium',
    total_attempts: totalAttempts,
  });

const mastery = (concept: string) => masteryLevelOf(useAppStore.getState().masteryMap, concept);

/** Resolves once no backend sync is in flight (updateMastery syncs fire-and-forget). */
const syncSettled = () =>
  new Promise<void>((resolve) => {
    if (!useAppStore.getState().isSyncing) {
      resolve();
      return;
    }
    const unsubscribe = useAppStore.subscribe((state) => {
      if (!state.isSyncing) {
        unsubscribe();
        resolve();
      }
    });
  });

describe('useAppStore', () => {
  beforeEach(() => {
    // Reset store to initial state
    useAppStore.setState({
      currentSubject: 'us_history',
      subjectTheme: null,
      highlightedConcepts: [],
      lastQuery: null,
      masteryMap: {},
      isSyncing: false,
      lastSyncError: null,
    });
    mockApi.reset();
  });

  afterEach(async () => {
    // Never let a pending sync from one test update the store during the next one
    await syncSettled();
    jest.restoreAllMocks();
    expect(mockApi.unexpected).toEqual([]);
  });

  describe('Highlighted Concepts', () => {
    it('sets highlighted concepts', () => {
      useAppStore.getState().setHighlightedConcepts(['Concept A', 'Concept B']);

      expect(useAppStore.getState().highlightedConcepts).toEqual(['Concept A', 'Concept B']);
    });

    it('clears highlighted concepts', () => {
      const { setHighlightedConcepts, clearHighlightedConcepts } = useAppStore.getState();

      setHighlightedConcepts(['Concept A']);
      clearHighlightedConcepts();

      expect(useAppStore.getState().highlightedConcepts).toEqual([]);
    });

    it('replaces previous concepts when setting new ones', () => {
      const { setHighlightedConcepts } = useAppStore.getState();

      setHighlightedConcepts(['Old Concept']);
      setHighlightedConcepts(['New Concept']);

      expect(useAppStore.getState().highlightedConcepts).toEqual(['New Concept']);
    });
  });

  describe('Last Query', () => {
    it('sets and clears the last query', () => {
      const { setLastQuery } = useAppStore.getState();

      setLastQuery('What is the American Revolution?');
      expect(useAppStore.getState().lastQuery).toBe('What is the American Revolution?');

      setLastQuery(null);
      expect(useAppStore.getState().lastQuery).toBeNull();
    });
  });

  describe('Subject', () => {
    it('sets the current subject and remembers it in localStorage', () => {
      useAppStore.getState().setCurrentSubject('economics');

      expect(useAppStore.getState().currentSubject).toBe('economics');
      expect(JSON.parse(localStorage.getItem(PREFERENCES_STORAGE_KEY) ?? '{}')).toEqual({
        state: { currentSubject: 'economics' },
        version: 0,
      });
    });

    it('only persists the subject', () => {
      useAppStore.getState().setHighlightedConcepts(['Concept A']);

      const stored = JSON.parse(localStorage.getItem(PREFERENCES_STORAGE_KEY) ?? '{}');
      expect(Object.keys(stored.state)).toEqual(['currentSubject']);
    });

    it('clears graph highlights from the previous subject', () => {
      useAppStore.setState({ highlightedConcepts: ['Stamp Act'], lastQuery: 'Why?' });

      useAppStore.getState().setCurrentSubject('economics');

      expect(useAppStore.getState()).toMatchObject({ highlightedConcepts: [], lastQuery: null });
    });

    it('keeps highlights when the subject does not change', () => {
      useAppStore.setState({ highlightedConcepts: ['Stamp Act'] });

      useAppStore.getState().setCurrentSubject('us_history');

      expect(useAppStore.getState().highlightedConcepts).toEqual(['Stamp Act']);
    });

    it('loads the theme of the current subject', async () => {
      const theme = {
        subject_id: 'economics',
        primary_color: '#d97706',
        secondary_color: '#fbbf24',
        accent_color: '#f59e0b',
        chapter_colors: {},
      };
      mockApi.on('GET /api/v1/subjects/economics/theme', json(theme));
      useAppStore.getState().setCurrentSubject('economics');

      await useAppStore.getState().loadSubjectTheme('economics');

      expect(useAppStore.getState().subjectTheme).toEqual(theme);
    });

    it('ignores a theme that arrives after the subject changed', async () => {
      mockApi.on('GET /api/v1/subjects/economics/theme', json({ subject_id: 'economics' }));

      const loading = useAppStore.getState().loadSubjectTheme('economics');
      await loading;

      // The current subject is still us_history
      expect(useAppStore.getState().subjectTheme).toBeNull();
    });

    it('keeps the previous theme when the theme request fails', async () => {
      const warn = jest.spyOn(console, 'warn').mockImplementation(() => {});
      mockApi.on('GET /api/v1/subjects/unknown/theme', json({ detail: 'Subject not found' }, 404));
      useAppStore.setState({ currentSubject: 'unknown' });

      await useAppStore.getState().loadSubjectTheme('unknown');

      expect(useAppStore.getState().subjectTheme).toBeNull();
      expect(warn).toHaveBeenCalledTimes(1);
      expect(warn).toHaveBeenCalledWith(
        'Could not load the theme of subject "unknown": Subject not found'
      );
    });
  });

  describe('Subject persistence', () => {
    afterEach(() => {
      localStorage.clear();
    });

    /** Load a fresh copy of the store module, as after a page reload. */
    function reloadStore() {
      let store!: typeof useAppStore;
      jest.isolateModules(() => {
        store = require('@/lib/store').useAppStore;
      });
      return store;
    }

    it('restores the remembered subject after a reload', () => {
      localStorage.setItem(
        PREFERENCES_STORAGE_KEY,
        JSON.stringify({ state: { currentSubject: 'economics' }, version: 0 })
      );

      const store = reloadStore();

      expect(store.getState().currentSubject).toBe('economics');
      // The server-rendered markup uses the default subject; React hydrates with it first.
      expect(store.getInitialState().currentSubject).toBe('us_history');
    });

    it.each([
      ['an invalid subject ID', JSON.stringify({ state: { currentSubject: '<script>' }, version: 0 })],
      ['a non-string subject', JSON.stringify({ state: { currentSubject: 42 }, version: 0 })],
      ['corrupt JSON', '{not json'],
    ])('falls back to the default subject for %s', (_label, stored) => {
      localStorage.setItem(PREFERENCES_STORAGE_KEY, stored);

      expect(reloadStore().getState().currentSubject).toBe('us_history');
    });
  });

  describe('Mastery Tracking', () => {
    it('initializes mastery for new concept', () => {
      expect(mastery('New Concept')).toBe(0.3); // Default initial mastery
    });

    it('updates mastery on correct answer', async () => {
      mockApi.on(MASTERY, masteryReply('Test Concept', 0.45));

      useAppStore.getState().updateMastery('Test Concept', true);

      // Local optimistic update
      expect(mastery('Test Concept')).toBeCloseTo(0.45, 1); // 0.3 + 0.15 = 0.45
      await syncSettled();
    });

    it('updates mastery on incorrect answer', async () => {
      mockApi.on(MASTERY, masteryReply('Test Concept', 0.2));

      useAppStore.getState().updateMastery('Test Concept', false);

      expect(mastery('Test Concept')).toBeCloseTo(0.2, 1); // 0.3 - 0.1 = 0.2
      await syncSettled();
    });

    it('clamps mastery to minimum 0.1', async () => {
      mockApi.on(MASTERY, masteryReply('Low Concept', 0.1));
      useAppStore.setState({
        masteryMap: {
          'Low Concept': { conceptName: 'Low Concept', masteryLevel: 0.15, attempts: 0, lastAssessed: null },
        },
      });

      useAppStore.getState().updateMastery('Low Concept', false);

      expect(mastery('Low Concept')).toBe(0.1);
      await syncSettled();
    });

    it('clamps mastery to maximum 1.0', async () => {
      mockApi.on(MASTERY, masteryReply('High Concept', 1.0));
      useAppStore.setState({
        masteryMap: {
          'High Concept': { conceptName: 'High Concept', masteryLevel: 0.95, attempts: 0, lastAssessed: null },
        },
      });

      useAppStore.getState().updateMastery('High Concept', true);

      expect(mastery('High Concept')).toBe(1.0);
      await syncSettled();
    });

    it('increments attempts and sets the assessment time', async () => {
      mockApi.on(MASTERY, masteryReply('Attempt Concept', 0.45));

      useAppStore.getState().updateMastery('Attempt Concept', true);

      const entry = useAppStore.getState().masteryMap['Attempt Concept'];
      expect(entry.attempts).toBe(1);
      expect(entry.lastAssessed).not.toBeNull();
      await syncSettled();
    });
  });

  describe('Backend Sync', () => {
    it('syncs mastery to backend on update', async () => {
      mockApi.on(MASTERY, masteryReply('Sync Concept', 0.52, 3));

      useAppStore.getState().updateMastery('Sync Concept', true);
      await syncSettled();

      expect(mockApi.calls(MASTERY)[0].body).toEqual({ concept: 'Sync Concept', correct: true });
      // The backend's estimate replaces the optimistic local value
      const entry = useAppStore.getState().masteryMap['Sync Concept'];
      expect(entry.masteryLevel).toBe(0.52);
      expect(entry.attempts).toBe(3);
    });

    it('records the detail of a failed sync', async () => {
      mockApi.on(MASTERY, json({ detail: 'Rate limit exceeded: 30 per 1 minute' }, 429));

      const result = await useAppStore.getState().syncMasteryToBackend('Error Concept', true);

      expect(result).toBeNull();
      expect(useAppStore.getState()).toMatchObject({
        isSyncing: false,
        lastSyncError: 'Rate limit exceeded: 30 per 1 minute',
      });
    });

    it('sets isSyncing during sync', async () => {
      let reply!: () => void;
      mockApi.on(
        MASTERY,
        () =>
          new Promise((resolve) => {
            reply = () => resolve(masteryReply('Sync Concept', 0.45));
          })
      );

      const syncPromise = useAppStore.getState().syncMasteryToBackend('Sync Concept', true);

      expect(useAppStore.getState().isSyncing).toBe(true);
      await new Promise((resolve) => setTimeout(resolve, 0));
      reply();
      await expect(syncPromise).resolves.toEqual(expect.objectContaining({ new_mastery: 0.45 }));
      expect(useAppStore.getState().isSyncing).toBe(false);
    });
  });

  describe('Load Mastery from Backend', () => {
    it('loads mastery profile from backend', async () => {
      mockApi.on(
        PROFILE,
        json({
          student_id: 'test-student',
          overall_ability: 0.6,
          mastery_levels: { 'Concept A': 0.8, 'Concept B': 0.5 },
          updated_at: '2024-01-01T00:00:00Z',
        })
      );

      await useAppStore.getState().loadMasteryFromBackend();

      expect(mastery('Concept A')).toBe(0.8);
      expect(mastery('Concept B')).toBe(0.5);
      expect(useAppStore.getState()).toMatchObject({ isSyncing: false, lastSyncError: null });
    });

    it('records the detail of a failed load', async () => {
      mockApi.on(PROFILE, json({ detail: 'Missing or invalid API key' }, 401));

      await useAppStore.getState().loadMasteryFromBackend();

      expect(useAppStore.getState().lastSyncError).toBe('Missing or invalid API key');
    });
  });

  describe('Reset Mastery', () => {
    const someMastery = {
      'Concept A': { conceptName: 'Concept A', masteryLevel: 0.8, attempts: 5, lastAssessed: '2024-01-01' },
    };

    it('resets mastery on backend', async () => {
      mockApi.on(RESET, json({ student_id: 'default', mastery_levels: {} }));
      useAppStore.setState({ masteryMap: someMastery, lastSyncError: 'old failure' });

      await useAppStore.getState().resetMasteryOnBackend();

      expect(mastery('Concept A')).toBe(0.3);
      expect(mockApi.calls(RESET)).toHaveLength(1);
      expect(useAppStore.getState()).toMatchObject({ isSyncing: false, lastSyncError: null });
    });

    it('rejects and keeps local mastery when the reset fails', async () => {
      mockApi.on(RESET, json({ detail: 'An internal error occurred' }, 500));
      useAppStore.setState({ masteryMap: someMastery });

      await expect(useAppStore.getState().resetMasteryOnBackend()).rejects.toMatchObject({
        status: 500,
        message: 'An internal error occurred',
      });

      expect(mastery('Concept A')).toBe(0.8);
      expect(useAppStore.getState().isSyncing).toBe(false);
    });
  });

  describe('State Isolation', () => {
    it('maintains separate state for different properties', async () => {
      mockApi.on(MASTERY, masteryReply('Test', 0.45));
      const { setHighlightedConcepts, setLastQuery, updateMastery } = useAppStore.getState();

      setHighlightedConcepts(['Concept']);
      setLastQuery('Query');
      updateMastery('Test', true);

      const state = useAppStore.getState();
      expect(state.highlightedConcepts).toEqual(['Concept']);
      expect(state.lastQuery).toBe('Query');
      expect(state.masteryMap['Test']).toBeDefined();
      await syncSettled();
    });
  });
});

describe('masteryLevelOf', () => {
  it('returns the stored mastery or the initial mastery', () => {
    const map = { A: { conceptName: 'A', masteryLevel: 0.9, attempts: 1, lastAssessed: null } };

    expect(masteryLevelOf(map, 'A')).toBe(0.9);
    expect(masteryLevelOf(map, 'B')).toBe(0.3);
  });
});

describe('useChatStore', () => {
  const stored = () => JSON.parse(sessionStorage.getItem(CHAT_STORAGE_KEY) ?? 'null');
  const conversation = (subject: string) => useChatStore.getState().conversations[subject];

  /** Save stored data as an earlier load of the page in this tab did. */
  const saveRaw = (conversations: unknown, version: unknown = CHAT_STORAGE_VERSION) =>
    sessionStorage.setItem(CHAT_STORAGE_KEY, JSON.stringify({ state: { conversations }, version }));

  /** A fresh copy of the store module, as after a page reload. */
  function reloadChatStore() {
    let store!: typeof useChatStore;
    jest.isolateModules(() => {
      store = require('@/lib/store').useChatStore;
    });
    return store;
  }

  /** A complete exchange: a question and its answer (without retrieval metadata). */
  const exchange = (question: string, answer = `Answer to ${question}`) => [
    { role: 'user', content: question },
    { role: 'assistant', content: answer, question },
  ];

  const completeAnswer = {
    role: 'assistant',
    content: 'A 1765 tax on printed paper.',
    question: 'What was the Stamp Act?',
    response: {
      question: 'What was the Stamp Act?',
      answer: 'A 1765 tax on printed paper.',
      sources: [{ text: 'Parliament passed the Stamp Act.', section: 'The Stamp Act', chapter: null }],
      expanded_concepts: ['Stamp Act'],
      related_concepts: null,
      kg_expansion_status: 'ok',
      retrieved_count: 1,
      window_expanded_count: null,
      model: 'llama3.1:8b',
      attribution: 'OpenStax US History',
    },
  };

  beforeEach(() => {
    useChatStore.setState({ conversations: {} });
    sessionStorage.clear();
  });

  afterEach(() => {
    jest.restoreAllMocks();
    sessionStorage.clear();
  });

  describe('Persisting', () => {
    it('adds a question with its streaming answer and saves it in sessionStorage', () => {
      const answerId = useChatStore.getState().addExchange('us_history', 'Why?');

      expect(answerId).toBe(2);
      const messages: ChatMessage[] = [
        { id: 1, role: 'user', content: 'Why?' },
        { id: 2, role: 'assistant', content: '', question: 'Why?', isStreaming: true },
      ];
      expect(conversation('us_history')).toEqual(messages);
      expect(stored()).toEqual({
        state: { conversations: { us_history: messages } },
        version: CHAT_STORAGE_VERSION,
      });
    });

    it('saves each update of a message', () => {
      const answerId = useChatStore.getState().addExchange('us_history', 'Why?');

      useChatStore
        .getState()
        .updateMessage('us_history', answerId, (message) => ({ ...message, content: 'Because' }));

      expect(conversation('us_history')[1].content).toBe('Because');
      expect(stored().state.conversations.us_history[1].content).toBe('Because');
    });

    it('ignores an update of a message that is gone', () => {
      const answerId = useChatStore.getState().addExchange('us_history', 'Why?');
      useChatStore.getState().clearConversation('us_history');

      useChatStore
        .getState()
        .updateMessage('us_history', answerId, (message) => ({ ...message, content: 'Late' }));

      expect(useChatStore.getState().conversations).toEqual({});
    });

    it('keeps one conversation per subject', () => {
      const { addExchange } = useChatStore.getState();

      addExchange('us_history', 'What was the Stamp Act?');
      addExchange('economics', 'What is GDP?');

      expect(conversation('us_history').map((message) => message.content)).toEqual([
        'What was the Stamp Act?',
        '',
      ]);
      expect(conversation('economics').map((message) => message.content)).toEqual([
        'What is GDP?',
        '',
      ]);
      expect(Object.keys(stored().state.conversations)).toEqual(['us_history', 'economics']);
    });

    it('stores the last messages of each subject only', () => {
      for (let index = 1; index <= 25; index++) {
        useChatStore.getState().addExchange('us_history', `Question ${index}`);
      }
      useChatStore.getState().addExchange('economics', 'What is GDP?');

      const saved = stored().state.conversations;
      expect(saved.us_history).toHaveLength(MAX_STORED_MESSAGES);
      // The 20 newest exchanges: the first five are left out
      expect(saved.us_history[0]).toEqual({ id: 11, role: 'user', content: 'Question 6' });
      expect(saved.us_history.at(-2).content).toBe('Question 25');
      expect(saved.economics).toHaveLength(2);
      // The page keeps showing the whole conversation
      expect(conversation('us_history')).toHaveLength(50);
    });

    it('does not store an answer without its question at the start', () => {
      const messages = [
        { id: 1, role: 'user', content: 'Question 0' },
        ...Array.from({ length: MAX_STORED_MESSAGES / 2 }, (_, index) => [
          { id: 2 * index + 2, role: 'assistant', content: `Answer ${index}`, question: `Question ${index}` },
          { id: 2 * index + 3, role: 'user', content: `Question ${index + 1}` },
        ]).flat(),
      ] as ChatMessage[];

      useChatStore.setState({ conversations: { us_history: messages } });

      const saved = stored().state.conversations.us_history;
      expect(saved).toHaveLength(MAX_STORED_MESSAGES - 1);
      expect(saved[0]).toEqual({ id: 3, role: 'user', content: 'Question 1' });
    });
  });

  describe('Clearing', () => {
    it('clears one subject, in memory and in sessionStorage', () => {
      const { addExchange, clearConversation } = useChatStore.getState();
      addExchange('us_history', 'What was the Stamp Act?');
      addExchange('economics', 'What is GDP?');

      clearConversation('us_history');

      expect(useChatStore.getState().conversations.us_history).toBeUndefined();
      expect(conversation('economics')).toHaveLength(2);
      expect(Object.keys(stored().state.conversations)).toEqual(['economics']);
    });

    it('numbers a new conversation from the start', () => {
      const { addExchange, clearConversation } = useChatStore.getState();
      addExchange('us_history', 'First');
      clearConversation('us_history');

      expect(addExchange('us_history', 'Second')).toBe(2);
    });
  });

  describe('Restoring', () => {
    it('reads sessionStorage only when asked to, after the first render', async () => {
      saveRaw({ us_history: exchange('What was the Stamp Act?') });
      const getItem = jest.spyOn(Storage.prototype, 'getItem');

      const store = reloadChatStore();

      // Creating the store (also during server rendering) reads nothing
      expect(store.getState().conversations).toEqual({});
      expect(getItem).not.toHaveBeenCalledWith(CHAT_STORAGE_KEY);

      await store.persist.rehydrate();

      expect(store.getState().conversations.us_history.map((message) => message.content)).toEqual([
        'What was the Stamp Act?',
        'Answer to What was the Stamp Act?',
      ]);
    });

    it('restores every subject after a reload, as saved', async () => {
      const { addExchange, updateMessage } = useChatStore.getState();
      const answerId = addExchange('us_history', 'What was the Stamp Act?');
      updateMessage('us_history', answerId, () => ({ ...completeAnswer, id: answerId } as ChatMessage));
      addExchange('economics', 'What is GDP?');
      updateMessage('economics', 2, (message) => ({ ...message, isStreaming: false, error: 'Busy' }));

      const store = reloadChatStore();
      await store.persist.rehydrate();

      expect(store.getState().conversations).toEqual({
        us_history: [
          { id: 1, role: 'user', content: 'What was the Stamp Act?' },
          { ...completeAnswer, id: 2 },
        ],
        economics: [
          { id: 1, role: 'user', content: 'What is GDP?' },
          { id: 2, role: 'assistant', content: '', question: 'What is GDP?', error: 'Busy' },
        ],
      });
    });

    it('marks an answer that was still streaming as interrupted', async () => {
      saveRaw({
        us_history: [
          { id: 1, role: 'user', content: 'Why?' },
          { id: 2, role: 'assistant', content: 'Because', question: 'Why?', isStreaming: true },
        ],
      });

      const store = reloadChatStore();
      await store.persist.rehydrate();

      expect(store.getState().conversations.us_history[1]).toEqual({
        id: 2,
        role: 'assistant',
        content: 'Because',
        question: 'Why?',
        interrupted: true,
      });
    });

    it('keeps a conversation in memory over its stored copy', async () => {
      useChatStore.getState().addExchange('us_history', 'Newer question');
      // An older copy, as left by a write that failed because storage was full
      saveRaw({ us_history: exchange('Older question'), economics: exchange('What is GDP?') });

      await useChatStore.persist.rehydrate();

      expect(conversation('us_history')[0].content).toBe('Newer question');
      expect(conversation('economics')[0].content).toBe('What is GDP?');
    });

    it('numbers the restored messages and continues after them', async () => {
      saveRaw({
        us_history: [
          { id: 7, ...exchange('First')[0] },
          { id: 7, ...exchange('First')[1] },
        ],
      });

      await useChatStore.persist.rehydrate();

      expect(conversation('us_history').map((message) => message.id)).toEqual([1, 2]);
      expect(useChatStore.getState().addExchange('us_history', 'Second')).toBe(4);
    });
  });

  describe('Malformed stored data', () => {
    const valid = exchange('What was the Stamp Act?');

    it.each([
      ['corrupt JSON', '{not json'],
      ['JSON null', 'null'],
      ['a number', '42'],
      ['no state', JSON.stringify({ version: CHAT_STORAGE_VERSION })],
      [
        'conversations that are a list',
        JSON.stringify({ state: { conversations: [valid] }, version: CHAT_STORAGE_VERSION }),
      ],
    ])('restores nothing from %s', async (_label, raw) => {
      sessionStorage.setItem(CHAT_STORAGE_KEY, raw);

      await expect(useChatStore.persist.rehydrate()).resolves.toBeUndefined();

      expect(useChatStore.getState().conversations).toEqual({});
    });

    it('leaves out invalid subjects and messages and keeps the rest', async () => {
      const { response } = completeAnswer;
      saveRaw({
        us_history: [
          ...valid,
          { role: 'system', content: 'Unknown role' },
          { role: 'user', content: 42 },
          { role: 'user', content: 'Bad flag', interrupted: 'yes' },
          'not a message',
          { ...completeAnswer, response: { ...response, model: { name: 'llama' } } },
          { ...completeAnswer, response: { ...response, sources: 'none' } },
          { ...completeAnswer, response: { ...response, sources: [{ text: 1 }] } },
          { ...completeAnswer, response: { ...response, related_concepts: [1, 2] } },
          { ...completeAnswer, response: { ...response, kg_expansion_status: 'maybe' } },
          { ...completeAnswer, response: { ...response, retrieved_count: '1' } },
          completeAnswer,
        ],
        '<script>': valid,
        // A computed key, so that it is an own property (and is stored)
        ['__proto__']: valid,
        economics: 'not a list',
        biology: [{ role: 'user' }],
      });

      await useChatStore.persist.rehydrate();

      const { conversations } = useChatStore.getState();
      expect(Object.keys(conversations)).toEqual(['us_history']);
      expect(conversations.us_history.map((message) => message.content)).toEqual([
        'What was the Stamp Act?',
        'Answer to What was the Stamp Act?',
        'A 1765 tax on printed paper.',
      ]);
      expect(conversations.us_history[2].response).toEqual(response);
      expect(Object.getPrototypeOf(conversations)).toBe(Object.prototype);
    });

    it('drops data stored by another version', async () => {
      const error = jest.spyOn(console, 'error');
      saveRaw({ us_history: valid }, CHAT_STORAGE_VERSION - 1);

      await useChatStore.persist.rehydrate();

      expect(useChatStore.getState().conversations).toEqual({});
      expect(stored()).toEqual({ state: { conversations: {} }, version: CHAT_STORAGE_VERSION });
      expect(error).not.toHaveBeenCalled();
    });
  });

  describe('Without sessionStorage', () => {
    it('keeps the conversation in memory when storage is full', () => {
      jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
        throw new DOMException('The quota has been exceeded.', 'QuotaExceededError');
      });

      expect(() => useChatStore.getState().addExchange('us_history', 'Why?')).not.toThrow();

      expect(conversation('us_history')).toHaveLength(2);
      expect(sessionStorage.getItem(CHAT_STORAGE_KEY)).toBeNull();
    });

    it('restores nothing, without failing, when storage is blocked', async () => {
      useChatStore.getState().addExchange('us_history', 'Why?');
      jest.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
        throw new DOMException('Access is denied.', 'SecurityError');
      });
      jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
        throw new DOMException('Access is denied.', 'SecurityError');
      });

      await expect(useChatStore.persist.rehydrate()).resolves.toBeUndefined();
      useChatStore.getState().clearConversation('us_history');

      expect(useChatStore.getState().conversations).toEqual({});
    });
  });
});
