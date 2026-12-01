import {
  analyzeFile,
  fetchInitial,
  fetchLastFeedback as apiFetchLastFeedback,
  searchKeyword,
  fetchTraitProfile,
  rerankBatch,
  undoFeedback,
} from '../api';
import type { Trait } from '../static/constants';
import { shouldFetchMore } from './search';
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
  queryId: number;
  uploadId: number | null;
}

function requireSession(state: AppState): SessionRef {
  if (!state.search.queryId) throw new Error('Run a search before giving feedback.');
  // The upload comes from the active search session, never from the shared analysis
  // slice: an upload that finishes while keyword mode is active stays image-only.
  return { queryId: state.search.queryId, uploadId: state.search.uploadId };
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
      dispatch({ type: 'UPLOAD_SUCCESS', uploadId: data.upload_id, analysis: data.analysis });
    } catch (err) {
      dispatch({ type: 'UPLOAD_FAILURE' });
      throw err instanceof Error ? err : new Error('Image analysis failed');
    }
  };
}

/** Undo preview is fetched after a search creates a query, for either mode. */
export function fetchLastFeedback(ref: SessionRef): (context: Pick<CommandContext, 'dispatch'>) => Promise<void> {
  return async ({ dispatch }) => {
    try {
      const event = await apiFetchLastFeedback(ref.queryId);
      dispatch({ type: 'LAST_FEEDBACK_RECEIVED', event: event ?? null, queryId: ref.queryId });
    } catch {
      // No feedback to undo: hide the undo button.
      dispatch({ type: 'LAST_FEEDBACK_RECEIVED', event: null, queryId: ref.queryId });
    }
  };
}

export function search(): Command {
  return async ({ state, dispatch }) => {
    const keyword = state.analysis.confirmedKeyword;
    const uploadId = state.analysis.uploadId;
    const filters = state.filters;
    // No mode toggle: search type is inferred from what the user did. A chosen photo => image search, otherwise keyword.
    const mode = uploadId ? 'image' : 'keyword';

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
      };
      const poolData = mode === 'keyword'
        ? await searchKeyword(common)
        : await fetchInitial({ ...common, uploadId: uploadId as number });
      console.log(`[INFO] Sending scrape request with filters: ${JSON.stringify(common)}`);
      dispatch({
        type: 'SCRAPE_SUCCESS',
        pool: poolData.pool || [],
        queryId: poolData.query_id,
        uploadId: mode === 'keyword' ? null : uploadId,
      });
      await fetchLastFeedback({ queryId: poolData.query_id, uploadId })({ dispatch });
    } catch (err) {
      dispatch({ type: 'REQUEST_FAILED' });
      throw err instanceof Error ? err : new Error('Failed fetching items with the chosen keyword.');
    }
  };
}

/** MORE/LESS on a card, optionally naming a physical trait. */
export function rerank(itemUrl: string, feedbackType: Direction, concept?: Trait): Command {
  return async ({ state, dispatch }) => {
    const ref = requireSession(state);

    const eventsCount = 1;
    const willFetch = shouldFetchMore(state.search.feedbacksSinceFetch, eventsCount);
    dispatch({ type: 'RERANK_START', fetchMore: willFetch });

    try {
      const rankedData = await rerankBatch({
        query_id: ref.queryId,
        upload_id: ref.uploadId ?? undefined,
        feedback: [{ item_url: itemUrl, feedback_type: feedbackType, concept: concept ?? null }],
        fetch_more: willFetch,
      });
      const common = { pool: rankedData.pool || [], eventsCount, fetchMore: willFetch };
      if (concept) {
        dispatch({ type: 'TRAIT_FEEDBACK_SUCCESS', ...common, itemUrl, concept, feedbackType });
      } else {
        dispatch({ type: 'VISUAL_FEEDBACK_SUCCESS', ...common });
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

    const eventsCount = feedback.length;
    const willFetch = shouldFetchMore(state.search.feedbacksSinceFetch, eventsCount);
    dispatch({ type: 'RERANK_START', fetchMore: willFetch });
    try {
      const rankedData = await rerankBatch({
        query_id: ref.queryId,
        upload_id: ref.uploadId ?? undefined,
        feedback,
        fetch_more: willFetch,
      });
      dispatch({
        type: 'TRAIT_PICKS_SUCCESS',
        pool: rankedData.pool || [],
        eventsCount,
        fetchMore: willFetch,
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
    const eventsCount = 1;
    const willFetch = shouldFetchMore(state.search.feedbacksSinceFetch, eventsCount);
    dispatch({ type: 'RERANK_START', fetchMore: willFetch });

    try {
      const rankedData = await rerankBatch({
        query_id: ref.queryId,
        upload_id: ref.uploadId ?? undefined,
        feedback: [
          {
            item_url: GLOBAL_FEEDBACK_ITEM_URL,
            feedback_type: active ? 'LESS' : 'MORE',
            aesthetic: normalized,
          },
        ],
        fetch_more: willFetch,
      });
      dispatch({
        type: 'AESTHETIC_SUCCESS',
        pool: rankedData.pool || [],
        eventsCount,
        fetchMore: willFetch,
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

export function confirmUndo(): Command {
  return async ({ state, dispatch }) => {
    const ref = requireSession(state);
    dispatch({ type: 'UNDO_START', queryId: ref.queryId });
    try {
      const rankedData = await undoFeedback({
        query_id: ref.queryId,
        upload_id: ref.uploadId ?? undefined,
        fetch_more: false,
      });
      dispatch({ type: 'UNDO_SUCCESS', pool: rankedData.pool || [], queryId: ref.queryId });
      await fetchLastFeedback(ref)({ dispatch });
    } catch (err: any) {
      // Reopen the confirmation so the user can retry or cancel.
      dispatch({ type: 'UNDO_ERROR', queryId: ref.queryId });
      throw new Error(err?.message || 'Undo failed');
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
      const profile = await fetchTraitProfile(ref.queryId, ref.uploadId, itemUrl);
      dispatch({ type: 'PROFILE_LOAD_SUCCESS', profile, queryId: ref.queryId });
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Trait profile unavailable';
      console.warn('[WARN] Trait profile failed:', message);
      dispatch({ type: 'PROFILE_LOAD_ERROR', message, queryId: ref.queryId });
    }
  };
}
