import type { components } from '../types/api';
import type { Trait } from '../static/constants';

export type Item = components['schemas']['ItemResponse'];
export type TraitProfile = components['schemas']['TraitProfileResponse'];

export type Direction = 'MORE' | 'LESS';
export type TraitPicks = Partial<Record<Trait, Direction>>;

/** Shape returned by GET /feedback/last, kept as-is so the preview stays server-truthful. */
export interface LastFeedback {
  item_url: string;
  feedback_type: string;
  concept?: string | null;
  aesthetic?: string | null;
  brand?: string | null;
}

/**
 * One value for "what the client is doing". Replaces independent busy flags so states
 * that cannot coexist (scraping vs reranking vs undoing) are unrepresentable.
 */
export type SearchStatus =
  | { kind: 'idle' }
  | { kind: 'scraping' }
  | { kind: 'reranking'; hasNewResults: boolean };

/** Explicit undo flow: no bar → preview → confirm → in-flight. */
export type UndoStage = 'hidden' | 'preview' | 'confirming' | 'undoing';

/** Background /fetch_more fires every N rating submissions (2, 4, 6…). */
export const PREFETCH_EVERY = 2;

/** Aesthetic events are global, so they carry a required but ignored item field. */
export const GLOBAL_FEEDBACK_ITEM_URL = 'global';
