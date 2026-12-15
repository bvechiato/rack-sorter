import {
  analyzeFile,
  fetchInitial,
  fetchLastFeedback as apiFetchLastFeedback,
  fetchMore,
  searchKeyword,
  fetchTraitProfile,
  rerankBatch,
  undoFeedback,
} from '../api';
import type { Trait } from '../static/constants';
import { MAX_BRAND_LENGTH, MAX_EXCLUDED_BRANDS, normalizeBrandKey } from './filters';
import { shouldPrefetchMore } from './search';
import type { AppAction, AppState } from './store';
import { GLOBAL_FEEDBACK_ITEM_URL } from './types';
import type { Direction, TraitPicks } from './types';

export interface CommandContext {
  state: AppState;
  dispatch: (action: AppAction) => void;
}

/** A state-layer effect: observes the current state, performs I/O, emits events. */
export type Command = (context: CommandContext) => Promise<void>;

const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;

interface SessionRef {
  sessionToken: string;
}

function requireSession(state: AppState): SessionRef {
  if (!state.search.sessionToken) throw new Error('Run a search before giving feedback.');
  return { sessionToken: state.search.sessionToken };
}

export function analyzeImage(file: File | null): Command {
  return async ({ dispatch }) => {
    if (!file) return;
    if (!file.type.startsWith('image/')) throw new Error('Please choose an image file.');
    if (file.size === 0) throw new Error('The selected image is empty.');
    if (file.size > MAX_UPLOAD_BYTES) throw new Error('Image is too large (max 10 MB).');

    dispatch({ type: 'UPLOAD_START' });
    try {
      const data = await analyzeFile(file);
      dispatch({ type: 'UPLOAD_SUCCESS', uploadToken: data.token, analysis: data.analysis });
    } catch (err) {
      dispatch({ type: 'UPLOAD_FAILURE' });
      throw err instanceof Error ? err : new Error('Image analysis failed');
    }
  };
}

/** Undo preview is fetched after a search creates a session, for either mode. */
export function fetchLastFeedback(ref: SessionRef): (context: Pick<CommandContext, 'dispatch'>) => Promise<void> {
  return async ({ dispatch }) => {
    try {
      const event = await apiFetchLastFeedback(ref.sessionToken);
      dispatch({ type: 'LAST_FEEDBACK_RECEIVED', event: event ?? null, sessionToken: ref.sessionToken });
    } catch {
      // No feedback to undo (or an expired session): hide the undo button.
      dispatch({ type: 'LAST_FEEDBACK_RECEIVED', event: null, sessionToken: ref.sessionToken });
    }
  };
}

export function search(): Command {
  return async ({ state, dispatch }) => {
    const keyword = state.analysis.confirmedKeyword;
    // An analysed photo yields the upload-phase token; its presence infers image mode.
    const uploadToken = state.analysis.uploadToken;
    const filters = state.filters;
    const mode = uploadToken ? 'image' : 'keyword';

    if (!keyword.trim()) throw new Error('Please provide or parse a lookup keyword first.');
    const price = Number(filters.maxPrice);
    if (filters.maxPrice !== '' && (!Number.isFinite(price) || price < 0)) {
      throw new Error('Enter a valid non-negative price cap.');
    }

    dispatch({ type: 'MODE_CHANGED', value: mode });
    dispatch({ type: 'SCRAPE_START' });
    try {
      const common = {
        keyword,
        selectedSizes: filters.selectedSizes.join(','),
        selectedCategory: filters.selectedCategory,
        selectedColors: filters.selectedColors.join(','),
        maxPrice: String(filters.maxPrice),
        selectedConditions: filters.selectedConditions.join(','),
        ...(filters.excludedBrands.length > 0 ? { excludedBrands: filters.excludedBrands } : {}),
      };
      const poolData = uploadToken
        ? await fetchInitial(common, uploadToken)
        : await searchKeyword(common);
      console.log(`[INFO] Sending scrape request with filters: ${JSON.stringify(common)}`);
      dispatch({
        type: 'SCRAPE_SUCCESS',
        pool: poolData.pool || [],
        sessionToken: poolData.token,
        uploadToken: mode === 'keyword' ? null : uploadToken,
      });
      await fetchLastFeedback({ sessionToken: poolData.token })({ dispatch });
    } catch (err) {
      dispatch({ type: 'REQUEST_FAILED' });
      throw err instanceof Error ? err : new Error('Failed fetching items with the chosen keyword.');
    }
  };
}

/** Fire a detached background page load; never blocks rerank or surfaces errors to the user. */
function prefetchMoreInBackground(
  state: AppState,
  dispatch: (action: AppAction) => void,
  sessionToken: string,
): void {
  if (!shouldPrefetchMore(state.search)) return;
  dispatch({ type: 'FETCH_MORE_START', sessionToken });
  void fetchMore(sessionToken)
    .then(result => {
      dispatch({
        type: 'FETCH_MORE_SUCCESS',
        sessionToken,
        added: result.added,
        exhausted: result.exhausted,
      });
    })
    .catch(err => {
      console.warn('[WARN] Background fetch_more failed:', err instanceof Error ? err.message : String(err));
      dispatch({ type: 'FETCH_MORE_FAILED', sessionToken });
    });
}

/** MORE/LESS on a card, optionally naming a physical trait. */
export function rerank(itemUrl: string, feedbackType: Direction, concept?: Trait): Command {
  return async ({ state, dispatch }) => {
    const ref = requireSession(state);

    dispatch({ type: 'RERANK_START' });
    prefetchMoreInBackground(state, dispatch, ref.sessionToken);

    try {
      const rankedData = await rerankBatch({
        feedback: [{ item_url: itemUrl, feedback_type: feedbackType, concept: concept ?? null }],
      }, ref.sessionToken);
      const pool = rankedData.pool || [];
      if (concept) {
        dispatch({ type: 'TRAIT_FEEDBACK_SUCCESS', pool, itemUrl, concept, feedbackType });
      } else {
        dispatch({ type: 'VISUAL_FEEDBACK_SUCCESS', pool });
      }
      await fetchLastFeedback(ref)({ dispatch });
    } catch (err) {
      dispatch({ type: 'REQUEST_FAILED' });
      throw err instanceof Error ? err : new Error('Vector calculation error');
    }
  };
}

/** The Tune sheet sends all queued physical picks together on Done. */
export function applyTraitPicks(itemUrl: string, picks: TraitPicks): Command {
  return async ({ state, dispatch }) => {
    const ref = requireSession(state);

    const feedback = (Object.entries(picks) as [Trait, Direction][]).map(
      ([concept, feedback_type]) => ({ item_url: itemUrl, feedback_type, concept }),
    );
    if (!feedback.length) return;

    dispatch({ type: 'RERANK_START' });
    prefetchMoreInBackground(state, dispatch, ref.sessionToken);

    try {
      const rankedData = await rerankBatch({ feedback }, ref.sessionToken);
      dispatch({
        type: 'TRAIT_PICKS_SUCCESS',
        pool: rankedData.pool || [],
        itemUrl,
        picks,
      });
      await fetchLastFeedback(ref)({ dispatch });
      await loadTraitProfile(itemUrl)({ state, dispatch });
    } catch (err) {
      dispatch({ type: 'REQUEST_FAILED' });
      throw err instanceof Error ? err : new Error('Vector calculation error');
    }
  };
}

/**
 * Toggles one global style phrase. The phrase carries the intent, so `feedback_type`
 * is only the switch (MORE = steer toward it, LESS = remove it). `item_url` is a
 * required carrier field the aesthetic lane ignores — there is no "clicked item".
 */
export function toggleAesthetic(phrase: string): Command {
  return async ({ state, dispatch }) => {
    const ref = requireSession(state);

    const normalized = phrase.trim();
    if (!normalized) return;
    const active = state.search.aesthetics.some(
      value => value.toLowerCase() === normalized.toLowerCase(),
    );

    dispatch({ type: 'RERANK_START' });
    prefetchMoreInBackground(state, dispatch, ref.sessionToken);

    try {
      const rankedData = await rerankBatch({
        feedback: [
          {
            item_url: GLOBAL_FEEDBACK_ITEM_URL,
            feedback_type: active ? 'LESS' : 'MORE',
            aesthetic: normalized,
          },
        ],
      }, ref.sessionToken);
      dispatch({
        type: 'AESTHETIC_SUCCESS',
        pool: rankedData.pool || [],
        phrase: normalized,
        active,
      });
      await fetchLastFeedback(ref)({ dispatch });
    } catch (err) {
      dispatch({ type: 'REQUEST_FAILED' });
      throw err instanceof Error ? err : new Error('Vector calculation error');
    }
  };
}

export function toggleExcludedBrand(brand: string): Command {
  return async ({ state, dispatch }) => {
    const ref = requireSession(state);

    const cleaned = brand.trim().slice(0, MAX_BRAND_LENGTH).trim();
    const key = normalizeBrandKey(cleaned);
    if (!key) return;

    const alreadyExcluded = state.filters.excludedBrands.some(
      existing => normalizeBrandKey(existing) === key,
    );
    if (!alreadyExcluded && state.filters.excludedBrands.length >= MAX_EXCLUDED_BRANDS) {
      throw new Error(`Maximum of ${MAX_EXCLUDED_BRANDS} excluded brands reached.`);
    }

    dispatch({ type: 'RERANK_START' });
    prefetchMoreInBackground(state, dispatch, ref.sessionToken);

    try {
      const rankedData = await rerankBatch({
        feedback: [
          {
            item_url: GLOBAL_FEEDBACK_ITEM_URL,
            feedback_type: alreadyExcluded ? 'MORE' : 'LESS',
            brand: cleaned,
          },
        ],
      }, ref.sessionToken);
      dispatch({
        type: 'BRAND_EXCLUSION_SUCCESS',
        pool: rankedData.pool || [],
        brand: cleaned,
        excluded: !alreadyExcluded,
      });
      await fetchLastFeedback(ref)({ dispatch });
    } catch (err) {
      dispatch({ type: 'REQUEST_FAILED' });
      throw err instanceof Error ? err : new Error('Failed to update excluded brands');
    }
  };
}

export function clearExcludedBrands(): Command {
  return async ({ state, dispatch }) => {
    if (state.filters.excludedBrands.length === 0) return;
    if (!state.search.sessionToken) {
      dispatch({ type: 'CLEAR_EXCLUDED_BRANDS' });
      return;
    }

    const ref = { sessionToken: state.search.sessionToken };
    dispatch({ type: 'RERANK_START' });

    try {
      const rankedData = await rerankBatch({
        feedback: state.filters.excludedBrands.map(brand => ({
          item_url: GLOBAL_FEEDBACK_ITEM_URL,
          feedback_type: 'MORE' as const,
          brand,
        })),
      }, ref.sessionToken);
      dispatch({
        type: 'CLEAR_EXCLUDED_BRANDS_SUCCESS',
        pool: rankedData.pool || [],
      });
      await fetchLastFeedback(ref)({ dispatch });
    } catch (err) {
      dispatch({ type: 'REQUEST_FAILED' });
      throw err instanceof Error ? err : new Error('Failed to clear excluded brands');
    }
  };
}

export function confirmUndo(): Command {
  return async ({ state, dispatch }) => {
    const ref = requireSession(state);
    dispatch({ type: 'UNDO_START', sessionToken: ref.sessionToken });
    try {
      const rankedData = await undoFeedback(ref.sessionToken);
      dispatch({ type: 'UNDO_SUCCESS', pool: rankedData.pool || [], sessionToken: ref.sessionToken });
      await fetchLastFeedback(ref)({ dispatch });
    } catch (err) {
      // Reopen the confirmation so the user can retry or cancel.
      dispatch({ type: 'UNDO_ERROR', sessionToken: ref.sessionToken });
      throw new Error((err instanceof Error && err.message) || 'Undo failed');
    }
  };
}

/** Opening the sheet also loads its debug radar; the view only sends the intent. */
export function openTraitSheet(itemUrl: string): Command {
  return async (context) => {
    context.dispatch({ type: 'OPEN_TRAIT_SHEET', itemUrl });
    await loadTraitProfile(itemUrl)(context);
  };
}

export function loadTraitProfile(itemUrl?: string): Command {
  return async ({ state, dispatch }) => {
    const ref = requireSession(state);
    dispatch({ type: 'PROFILE_LOAD_START' });
    try {
      const profile = await fetchTraitProfile(ref.sessionToken, itemUrl);
      dispatch({ type: 'PROFILE_LOAD_SUCCESS', profile, sessionToken: ref.sessionToken });
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Trait profile unavailable';
      console.warn('[WARN] Trait profile failed:', message);
      dispatch({ type: 'PROFILE_LOAD_ERROR', message, sessionToken: ref.sessionToken });
    }
  };
}
