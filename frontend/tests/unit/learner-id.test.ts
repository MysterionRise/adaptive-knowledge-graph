/**
 * Each browser keeps its own learner (#350): a random id in localStorage, sent as `student_id`.
 *
 * Every test loads a fresh copy of the module, because the module keeps the page's id in memory
 * when localStorage cannot keep it.
 */
type LearnerIdModule = typeof import('@/lib/learner-id');

const KEY = 'akg-learner-id';
const GENERATED_ID = /^l-[0-9a-f]{32}$/;
/** STUDENT_ID_PATTERN in backend/app/ui_payloads/constraints.py. */
const API_PATTERN = /^[A-Za-z0-9_.-]{1,64}$/;

function freshModule(): LearnerIdModule {
  let loaded: LearnerIdModule | undefined;
  jest.isolateModules(() => {
    loaded = jest.requireActual<LearnerIdModule>('@/lib/learner-id');
  });
  if (!loaded) throw new Error('learner-id did not load');
  return loaded;
}

describe('learner id', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  afterEach(() => {
    jest.restoreAllMocks();
  });

  it('uses the storage key and the pattern of the API', () => {
    const { LEARNER_ID_PATTERN, LEARNER_ID_STORAGE_KEY } = freshModule();

    expect(LEARNER_ID_STORAGE_KEY).toBe(KEY);
    expect(LEARNER_ID_PATTERN.source).toBe(API_PATTERN.source);
  });

  it('creates a random id that the API accepts and keeps it in localStorage', () => {
    const { getLearnerId } = freshModule();

    const id = getLearnerId();

    expect(id).toMatch(GENERATED_ID);
    expect(id).toMatch(API_PATTERN);
    expect(localStorage.getItem(KEY)).toBe(id);
    expect(getLearnerId()).toBe(id);
  });

  it('reads the stored id after a reload', () => {
    const id = freshModule().getLearnerId();

    expect(freshModule().getLearnerId()).toBe(id);
  });

  it('gives another browser another id', () => {
    const first = freshModule().getLearnerId();
    localStorage.clear(); // a second browser: storage of its own

    const second = freshModule().getLearnerId();

    expect(second).toMatch(GENERATED_ID);
    expect(second).not.toBe(first);
  });

  it('draws the id from crypto.getRandomValues', () => {
    const { newLearnerId } = freshModule();
    jest.spyOn(crypto, 'getRandomValues').mockImplementation((array) => {
      (array as Uint8Array).set(Array.from({ length: 16 }, (_, index) => index * 17));
      return array;
    });

    expect(newLearnerId()).toBe('l-00112233445566778899aabbccddeeff');
  });

  it('keeps a stored id the API accepts', () => {
    localStorage.setItem(KEY, 'learner_2.b-C');

    expect(freshModule().getLearnerId()).toBe('learner_2.b-C');
  });

  it.each([
    ['an empty value', ''],
    ['spaces', 'my learner'],
    ['markup', '<script>'],
    ['a path', '../default'],
    ['65 characters', 'a'.repeat(65)],
  ])('replaces a stored id with %s, which the API would reject', (_case, tampered) => {
    localStorage.setItem(KEY, tampered);

    const id = freshModule().getLearnerId();

    expect(id).toMatch(GENERATED_ID);
    expect(localStorage.getItem(KEY)).toBe(id);
  });

  it('keeps the id in memory when localStorage throws', () => {
    const getItem = jest.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError');
    });
    const setItem = jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError');
    });
    const { getLearnerId } = freshModule();

    const id = getLearnerId();

    expect(id).toMatch(GENERATED_ID);
    expect(getLearnerId()).toBe(id);
    expect(getItem).toHaveBeenCalledWith(KEY);
    expect(setItem).toHaveBeenCalledWith(KEY, id);
  });

  it('keeps the id in memory when localStorage is full', () => {
    const setItem = jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('full', 'QuotaExceededError');
    });
    const { getLearnerId } = freshModule();

    const id = getLearnerId();

    expect(setItem).toHaveBeenCalledWith(KEY, id);
    expect(localStorage.getItem(KEY)).toBeNull();
    expect(getLearnerId()).toBe(id);
  });

  it('keeps the page\'s learner when the stored id disappears', () => {
    const { getLearnerId } = freshModule();
    const id = getLearnerId();

    localStorage.removeItem(KEY);

    expect(getLearnerId()).toBe(id);
    expect(localStorage.getItem(KEY)).toBe(id);
  });
});
