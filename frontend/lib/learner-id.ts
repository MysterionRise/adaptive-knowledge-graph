/**
 * The learner of this browser (#350).
 *
 * The API keeps one learner profile per `student_id` and uses the learner "default" when a
 * request names none, which made every visitor share one profile. Until the API has learner
 * identity (#73), each browser picks a random id once, keeps it in localStorage and sends it
 * with every learner request (`api-client.ts`), so a new browser, or a private window, starts
 * with no progress.
 *
 * The id is not an account and proves nothing: anyone who knows it (and holds the API key, when
 * one is set) can read or change that learner's profile, and it travels in request URLs.
 */

/** localStorage key of the learner id. */
export const LEARNER_ID_STORAGE_KEY = 'akg-learner-id';

/** Learner ids the API accepts: `STUDENT_ID_PATTERN` in backend/app/ui_payloads/constraints.py. */
export const LEARNER_ID_PATTERN = /^[A-Za-z0-9_.-]{1,64}$/;

/** Random bytes in a new learner id: 128 bits, written as 32 hex characters. */
const ID_BYTES = 16;

/** The id of this page when localStorage cannot keep it (blocked, full or absent). */
let pageLearnerId: string | null = null;

/**
 * A new random learner id: `l-` and 32 hex characters. `crypto.getRandomValues` works on plain
 * HTTP too (a demo on a LAN address), where `crypto.randomUUID` is undefined.
 */
export function newLearnerId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(ID_BYTES));
  return `l-${Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')}`;
}

function storedLearnerId(): string | null {
  try {
    return window.localStorage.getItem(LEARNER_ID_STORAGE_KEY);
  } catch {
    // Blocked storage, or no window (server rendering)
    return null;
  }
}

function storeLearnerId(id: string): void {
  try {
    window.localStorage.setItem(LEARNER_ID_STORAGE_KEY, id);
  } catch {
    // Full or blocked: the id lasts as long as the page
  }
}

/**
 * The learner id of this browser, created on first use. A stored value the API would reject
 * (edited by hand, say) is replaced by a new id. When localStorage cannot keep the id, the page
 * keeps it in memory, so the learner lasts until the page is reloaded.
 */
export function getLearnerId(): string {
  const stored = storedLearnerId();
  if (stored !== null && LEARNER_ID_PATTERN.test(stored)) {
    pageLearnerId = stored;
    return stored;
  }
  pageLearnerId ??= newLearnerId();
  storeLearnerId(pageLearnerId);
  return pageLearnerId;
}
