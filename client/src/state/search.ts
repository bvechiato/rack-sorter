import type { Trait } from '../static/constants';
import { PREFETCH_EVERY } from './types';
import type {
  Direction,
  Item,
  LastFeedback,
  SearchStatus,
  TraitPicks,
  TraitProfile,
  UndoStage,
} from './types';

export interface SearchState {
  products: Item[];
  status: SearchStatus;
  traitPicks: Record<string, TraitPicks>;
  aesthetics: string[];
  /** Session the aesthetic list belongs to; a new search starts a clean list. */
  aestheticsSessionToken: string | null;
  /** Token every feedback, undo and profile request is scoped to. */
  sessionToken: string | null;
  /** Upload-phase token, kept for correlation; null for keyword searches. */
  uploadToken: string | null;
  feedbacksSinceFetch: number;
  /** True while a detached background /fetch_more request is in flight. */
  fetchingMore: boolean;
  /** True once background /fetch_more added unseen items awaiting the next rerank. */
  hasFreshPool: boolean;
  /** True once /fetch_more reported no more catalogue pages are available. */
  poolExhausted: boolean;
  lastFeedback: LastFeedback | null;
  undoStage: UndoStage;
  traitProfile: TraitProfile | null;
  profileError: string | null;
  profileLoading: boolean;
}

export const initialSearchState: SearchState = {
  products: [],
  status: { kind: 'idle' },
  traitPicks: {},
  aesthetics: [],
  aestheticsSessionToken: null,
  sessionToken: null,
  uploadToken: null,
  feedbacksSinceFetch: 0,
  fetchingMore: false,
  hasFreshPool: false,
  poolExhausted: false,
  lastFeedback: null,
  undoStage: 'hidden',
  traitProfile: null,
  profileError: null,
  profileLoading: false,
};

export type SearchAction =
  | { type: 'SCRAPE_START' }
  | { type: 'SCRAPE_SUCCESS'; pool: Item[]; sessionToken: string; uploadToken?: string | null }
  | { type: 'RERANK_START' }
  | { type: 'VISUAL_FEEDBACK_SUCCESS'; pool: Item[] }
  | {
      type: 'TRAIT_FEEDBACK_SUCCESS';
      pool: Item[];
      itemUrl: string;
      concept: Trait;
      feedbackType: Direction;
    }
  | {
      type: 'TRAIT_PICKS_SUCCESS';
      pool: Item[];
      itemUrl: string;
      picks: TraitPicks;
    }
  | {
      type: 'AESTHETIC_SUCCESS';
      pool: Item[];
      phrase: string;
      active: boolean;
    }
  | {
      type: 'BRAND_EXCLUSION_SUCCESS';
      pool: Item[];
      brand: string;
      excluded: boolean;
    }
  | {
      type: 'CLEAR_EXCLUDED_BRANDS_SUCCESS';
      pool: Item[];
    }
  | { type: 'FETCH_MORE_START'; sessionToken: string }
  | { type: 'FETCH_MORE_SUCCESS'; sessionToken: string; added: number; exhausted: boolean }
  | { type: 'FETCH_MORE_FAILED'; sessionToken: string }
  | { type: 'REQUEST_FAILED' }
  | { type: 'LAST_FEEDBACK_RECEIVED'; event: LastFeedback | null; sessionToken: string }
  | { type: 'UNDO_REQUEST' }
  | { type: 'UNDO_CANCEL' }
  | { type: 'UNDO_START'; sessionToken: string }
  | { type: 'UNDO_SUCCESS'; pool: Item[]; sessionToken: string }
  | { type: 'UNDO_ERROR'; sessionToken: string }
  | { type: 'PROFILE_LOAD_START' }
  | { type: 'PROFILE_LOAD_SUCCESS'; profile: TraitProfile; sessionToken: string }
  | { type: 'PROFILE_LOAD_ERROR'; message: string; sessionToken: string };

/** Aesthetic phrases and brand exclusions are removed by their own chips, never by the undo bar. */
function isUndoable(event: LastFeedback | null): boolean {
  return Boolean(event && !event.aesthetic && !event.brand);
}

/** True when this rating submission should fire a background /fetch_more call. */
export const shouldPrefetchMore = (state: SearchState): boolean =>
  !state.poolExhausted && !state.fetchingMore && state.feedbacksSinceFetch + 1 >= PREFETCH_EVERY;

function applyRerank(state: SearchState, pool: Item[]): SearchState {
  const consumedFreshPool = state.status.kind === 'reranking' && state.status.hasNewResults;
  const nextCount = state.feedbacksSinceFetch + 1;
  return {
    ...state,
    products: pool || [],
    feedbacksSinceFetch: nextCount >= PREFETCH_EVERY ? 0 : nextCount,
    hasFreshPool: consumedFreshPool ? false : state.hasFreshPool,
    status: { kind: 'idle' },
  };
}

export function searchReducer(state: SearchState, action: SearchAction): SearchState {
  switch (action.type) {
    case 'SCRAPE_START':
      return { ...state, status: { kind: 'scraping' } };

    case 'SCRAPE_SUCCESS':
      return {
        ...state,
        products: action.pool || [],
        status: { kind: 'idle' },
        traitPicks: {},
        aesthetics: [],
        aestheticsSessionToken: action.sessionToken,
        sessionToken: action.sessionToken,
        uploadToken: action.uploadToken ?? null,
        feedbacksSinceFetch: 0,
        fetchingMore: false,
        hasFreshPool: false,
        poolExhausted: false,
        lastFeedback: null,
        undoStage: 'hidden',
        traitProfile: null,
        profileError: null,
      };

    case 'RERANK_START':
      return { ...state, status: { kind: 'reranking', hasNewResults: state.hasFreshPool } };

    case 'VISUAL_FEEDBACK_SUCCESS':
      return applyRerank(state, action.pool);

    case 'TRAIT_FEEDBACK_SUCCESS':
      return {
        ...applyRerank(state, action.pool),
        traitPicks: {
          ...state.traitPicks,
          [action.itemUrl]: { ...state.traitPicks[action.itemUrl], [action.concept]: action.feedbackType },
        },
      };

    case 'TRAIT_PICKS_SUCCESS':
      return {
        ...applyRerank(state, action.pool),
        traitPicks: { ...state.traitPicks, [action.itemUrl]: action.picks },
      };

    case 'AESTHETIC_SUCCESS': {
      const phrase = action.phrase.trim();
      return {
        ...applyRerank(state, action.pool),
        aesthetics: action.active
          ? state.aesthetics.filter(value => value.toLowerCase() !== phrase.toLowerCase())
          : [...state.aesthetics, phrase],
      };
    }

    case 'BRAND_EXCLUSION_SUCCESS':
    case 'CLEAR_EXCLUDED_BRANDS_SUCCESS':
      return applyRerank(state, action.pool);

    case 'FETCH_MORE_START':
      if (state.sessionToken !== action.sessionToken) return state;
      return { ...state, fetchingMore: true };

    case 'FETCH_MORE_SUCCESS':
      if (state.sessionToken !== action.sessionToken) return state;
      return {
        ...state,
        fetchingMore: false,
        hasFreshPool: state.hasFreshPool || action.added > 0,
        poolExhausted: state.poolExhausted || action.exhausted,
      };

    case 'FETCH_MORE_FAILED':
      if (state.sessionToken !== action.sessionToken) return state;
      return { ...state, fetchingMore: false };

    case 'REQUEST_FAILED':
      return { ...state, status: { kind: 'idle' } };

    case 'LAST_FEEDBACK_RECEIVED':
      if (state.sessionToken !== action.sessionToken) return state;
      return {
        ...state,
        lastFeedback: action.event,
        // Never yank a confirmation dialog away from the user mid-confirm; otherwise
        // a newly fetched event promotes an idle bar into the preview stage.
        undoStage:
          state.undoStage === 'confirming' || state.undoStage === 'undoing'
            ? state.undoStage
            : isUndoable(action.event)
              ? 'preview'
              : 'hidden',
      };

    case 'UNDO_REQUEST':
      return state.undoStage === 'preview'
        ? { ...state, undoStage: 'confirming' }
        : state;

    case 'UNDO_CANCEL':
      return state.undoStage === 'confirming'
        ? {
            ...state,
            undoStage: isUndoable(state.lastFeedback) ? 'preview' : 'hidden',
          }
        : state;

    // Only the undo stage tracks the in-flight operation; `status` stays idle so cards
    // remain interactive, matching the pre-refactor behaviour.
    case 'UNDO_START':
      if (state.sessionToken !== action.sessionToken) return state;
      return { ...state, undoStage: 'undoing' };

    case 'UNDO_SUCCESS':
      if (state.sessionToken !== action.sessionToken) return state;
      // The just-undone event is still in state; hide now, then LAST_FEEDBACK_RECEIVED
      // promotes the bar to the next-most-recent event, or leaves it hidden.
      return {
        ...state,
        products: action.pool || [],
        feedbacksSinceFetch: Math.max(0, state.feedbacksSinceFetch - 1),
        undoStage: 'hidden',
      };

    // Never resurrect a confirmation the user cancelled while undo was in flight.
    case 'UNDO_ERROR':
      if (state.sessionToken !== action.sessionToken) return state;
      return state.undoStage === 'undoing'
        ? { ...state, undoStage: 'confirming' }
        : state;

    case 'PROFILE_LOAD_START':
      return { ...state, profileError: null, profileLoading: true };

    case 'PROFILE_LOAD_SUCCESS':
      if (state.sessionToken !== action.sessionToken) return state;
      return { ...state, traitProfile: action.profile, profileLoading: false };

    case 'PROFILE_LOAD_ERROR':
      if (state.sessionToken !== action.sessionToken) return state;
      return { ...state, profileError: action.message, profileLoading: false };

    default:
      return state;
  }
}

export const selectLoading = (state: SearchState): boolean =>
  state.status.kind === 'scraping' || state.status.kind === 'reranking';

export const selectSearching = (state: SearchState): boolean =>
  state.status.kind === 'scraping';

export const selectRefreshingWithNewResults = (state: SearchState): boolean =>
  state.status.kind === 'reranking' && state.status.hasNewResults;

/** Ratings remaining until the next rerank surfaces a fresh page, or null once exhausted. */
export const selectRatingsUntilNewResults = (state: SearchState): number | null => {
  if (state.hasFreshPool || state.fetchingMore) return 1;
  if (state.poolExhausted) return null;
  return PREFETCH_EVERY + 1 - state.feedbacksSinceFetch;
};

export const selectUndoing = (state: SearchState): boolean =>
  state.undoStage === 'undoing';

/** Any in-flight I/O bound to this session; tabs stay put until it settles. */
export const selectBusy = (state: SearchState): boolean =>
  selectLoading(state) || selectUndoing(state) || state.profileLoading;

/** Human-readable label for the undo bar, derived from server feedback + current pool. */
export function selectUndoPreview(state: SearchState): string | null {
  const { lastFeedback } = state;
  if (!lastFeedback || lastFeedback.aesthetic || lastFeedback.brand) return null;
  if (lastFeedback.concept) return `${lastFeedback.feedback_type} ${lastFeedback.concept}`;

  const item = state.products.find(product => product.url === lastFeedback.item_url);
  // Card titles pack brand/condition/size/price after the first comma; only the name is
  // needed here, quoted for clarity.
  const name = item ? item.title.split(',')[0].trim() : 'a card';
  return `${lastFeedback.feedback_type} like \`${name}\``;
}
