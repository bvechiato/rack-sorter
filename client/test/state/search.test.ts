import { describe, expect, it } from 'vitest';
import {
  initialSearchState,
  searchReducer,
  selectBusy,
  selectUndoing,
  selectFetchingMore,
  selectLoading,
  selectSearching,
  selectUndoPreview,
} from '../../src/state/search';
import type { SearchAction, SearchState } from '../../src/state/search';
import type { Item, LastFeedback, TraitProfile } from '../../src/state/types';

const QUERY_ID = 'rs_session_7';

const pool = (url: string): Item[] => [
  {
    url,
    image_url: `${url}.jpg`,
    title: 'Blue linen shirt, Brand: X, Size: S, 12.00 £',
    similarity_score: 0.8,
  } as Item,
];

const event = (overrides: Partial<LastFeedback> = {}): LastFeedback => ({
  item_url: 'u1',
  feedback_type: 'MORE',
  concept: null,
  aesthetic: null,
  ...overrides,
});

const profile = (): TraitProfile => ({ axes: [] } as unknown as TraitProfile);

/** Stamped events are ignored until a scrape has established the active query. */
function session(state: SearchState = initialSearchState, sessionToken = QUERY_ID): SearchState {
  return searchReducer(state, {
    type: 'SCRAPE_SUCCESS',
    pool: [],
    sessionToken,
    uploadToken: null,
  });
}

function run(state: SearchState, ...actions: SearchAction[]): SearchState {
  return actions.reduce(searchReducer, state);
}

describe('search status union', () => {
  it('derives every render flag from one status value', () => {
    const scraping = searchReducer(initialSearchState, { type: 'SCRAPE_START' });
    expect(selectLoading(scraping)).toBe(true);
    expect(selectSearching(scraping)).toBe(true);
    expect(selectFetchingMore(scraping)).toBe(false);
    expect(selectUndoing(scraping)).toBe(false);

    const reranking = searchReducer(initialSearchState, {
      type: 'RERANK_START',
      fetchMore: true,
    });
    expect(selectLoading(reranking)).toBe(true);
    expect(selectSearching(reranking)).toBe(false);
    expect(selectFetchingMore(reranking)).toBe(true);
    expect(selectUndoing(reranking)).toBe(false);

    const undoing = searchReducer(session(), {
      type: 'UNDO_START',
      sessionToken: QUERY_ID,
    });
    expect(selectLoading(undoing)).toBe(false);
    expect(selectUndoing(undoing)).toBe(true);
    expect(selectFetchingMore(undoing)).toBe(false);
  });

  it('returns to idle when a request fails', () => {
    const failed = run(
      initialSearchState,
      { type: 'SCRAPE_START' },
      { type: 'REQUEST_FAILED' },
    );
    expect(failed.status).toEqual({ kind: 'idle' });
    expect(selectLoading(failed)).toBe(false);
  });
});

describe('search pool transitions', () => {
  it('resets steering, cadence, undo and profile on a new search', () => {
    const steered = run(
      session(),
      { type: 'VISUAL_FEEDBACK_SUCCESS', pool: pool('u1'), eventsCount: 1, fetchMore: false },
      {
        type: 'TRAIT_PICKS_SUCCESS',
        pool: pool('u1'),
        eventsCount: 1,
        fetchMore: false,
        itemUrl: 'u1',
        picks: { fit: 'MORE' },
      },
      { type: 'LAST_FEEDBACK_RECEIVED', event: event(), sessionToken: QUERY_ID },
      { type: 'UNDO_REQUEST' },
      { type: 'PROFILE_LOAD_SUCCESS', profile: profile(), sessionToken: QUERY_ID },
    );

    const reset = searchReducer(steered, {
      type: 'SCRAPE_SUCCESS',
      pool: pool('u2'),
      sessionToken: 'rs_session_2',
      uploadToken: 'rs_upload_7',
    });

    expect(reset.products).toEqual(pool('u2'));
    expect(reset.sessionToken).toBe('rs_session_2');
    expect(reset.uploadToken).toBe('rs_upload_7');
    expect(reset.aestheticsSessionToken).toBe('rs_session_2');
    expect(reset.traitPicks).toEqual({});
    expect(reset.feedbacksSinceFetch).toBe(0);
    expect(reset.lastFeedback).toBeNull();
    expect(reset.undoStage).toBe('hidden');
    expect(reset.traitProfile).toBeNull();
    expect(reset.profileError).toBeNull();
    expect(reset.status).toEqual({ kind: 'idle' });
  });

  it('keys the aesthetic list to a query and discards it on the next search', () => {
    const aesthetic: SearchAction = {
      type: 'AESTHETIC_SUCCESS',
      pool: [],
      eventsCount: 1,
      fetchMore: false,
      phrase: 'formal',
      active: false,
    };
    // A toggle is only available after a pool exists, so the first scrape claims the
    // query id before the aesthetic is added.
    const scraped = searchReducer(initialSearchState, {
      type: 'SCRAPE_SUCCESS',
      pool: [],
      sessionToken: 'rs_session_7',
      uploadToken: null,
    });
    const steered = searchReducer(scraped, aesthetic);
    expect(steered.aesthetics).toEqual(['formal']);
    expect(steered.aestheticsSessionToken).toBe('rs_session_7');

    const nextQuery = searchReducer(steered, {
      type: 'SCRAPE_SUCCESS',
      pool: [],
      sessionToken: 'rs_session_8',
      uploadToken: null,
    });
    expect(nextQuery.aesthetics).toEqual([]);
    expect(nextQuery.aestheticsSessionToken).toBe('rs_session_8');
  });

  it('replaces the session upload id on each scrape, including a keyword search', () => {
    const image = searchReducer(initialSearchState, {
      type: 'SCRAPE_SUCCESS', pool: pool('u1'), sessionToken: 'rs_session_9', uploadToken: 'rs_upload_3',
    });
    expect(image.sessionToken).toBe('rs_session_9');
    expect(image.uploadToken).toBe('rs_upload_3');

    const keyword = searchReducer(image, {
      type: 'SCRAPE_SUCCESS', pool: pool('u2'), sessionToken: 'rs_session_10', uploadToken: null,
    });
    expect(keyword.sessionToken).toBe('rs_session_10');
    expect(keyword.uploadToken).toBeNull();
  });

  it('toggles aesthetic phrases case-insensitively', () => {
    let state = searchReducer(initialSearchState, {
      type: 'AESTHETIC_SUCCESS',
      pool: [],
      eventsCount: 1,
      fetchMore: false,
      phrase: ' Formal ',
      active: false,
    });
    expect(state.aesthetics).toEqual(['Formal']);

    state = searchReducer(state, {
      type: 'AESTHETIC_SUCCESS',
      pool: [],
      eventsCount: 1,
      fetchMore: false,
      phrase: 'formal',
      active: true,
    });
    expect(state.aesthetics).toEqual([]);
  });

  it('accumulates the cadence counter and zeroes it on a page fetch', () => {
    let state = initialSearchState;
    for (let i = 0; i < 2; i += 1) {
      state = searchReducer(state, {
        type: 'VISUAL_FEEDBACK_SUCCESS',
        pool: [],
        eventsCount: 1,
        fetchMore: false,
      });
    }
    expect(state.feedbacksSinceFetch).toBe(2);

    state = searchReducer(state, {
      type: 'VISUAL_FEEDBACK_SUCCESS',
      pool: [],
      eventsCount: 1,
      fetchMore: true,
    });
    expect(state.feedbacksSinceFetch).toBe(0);
  });

  it('records a single trait pick and replaces the set applied by the Tune sheet', () => {
    let state = searchReducer(initialSearchState, {
      type: 'TRAIT_FEEDBACK_SUCCESS',
      pool: pool('u1'),
      eventsCount: 1,
      fetchMore: false,
      itemUrl: 'u1',
      concept: 'fit',
      feedbackType: 'MORE',
    });
    expect(state.traitPicks.u1).toEqual({ fit: 'MORE' });

    state = searchReducer(state, {
      type: 'TRAIT_PICKS_SUCCESS',
      pool: pool('u1'),
      eventsCount: 1,
      fetchMore: false,
      itemUrl: 'u1',
      picks: { sleeves: 'LESS' },
    });
    expect(state.traitPicks.u1).toEqual({ sleeves: 'LESS' });
  });
});

describe('undo flow', () => {
  it('moves hidden → preview → confirming → undoing → hidden and gives back a slot', () => {
    let state = run(
      session(),
      { type: 'VISUAL_FEEDBACK_SUCCESS', pool: [], eventsCount: 1, fetchMore: false },
      { type: 'VISUAL_FEEDBACK_SUCCESS', pool: [], eventsCount: 1, fetchMore: false },
    );
    expect(state.feedbacksSinceFetch).toBe(2);

    state = searchReducer(state, {
      type: 'LAST_FEEDBACK_RECEIVED', event: event(), sessionToken: QUERY_ID,
    });
    expect(state.undoStage).toBe('preview');
    state = searchReducer(state, { type: 'UNDO_REQUEST' });
    expect(state.undoStage).toBe('confirming');
    state = searchReducer(state, { type: 'UNDO_CANCEL' });
    expect(state.undoStage).toBe('preview');

    state = run(
      state,
      { type: 'UNDO_REQUEST' },
      { type: 'UNDO_START', sessionToken: QUERY_ID },
    );
    expect(state.undoStage).toBe('undoing');
    expect(selectUndoing(state)).toBe(true);

    state = searchReducer(state, {
      type: 'UNDO_SUCCESS', pool: [], sessionToken: QUERY_ID,
    });
    expect(state.undoStage).toBe('hidden');
    expect(state.feedbacksSinceFetch).toBe(1);
    expect(selectUndoing(state)).toBe(false);
  });

  it('clamps the cadence slot at zero and promotes the next event to preview', () => {
    let state = run(
      session(),
      { type: 'LAST_FEEDBACK_RECEIVED', event: event(), sessionToken: QUERY_ID },
      { type: 'UNDO_REQUEST' },
      { type: 'UNDO_START', sessionToken: QUERY_ID },
      { type: 'UNDO_SUCCESS', pool: [], sessionToken: QUERY_ID },
    );
    expect(state.feedbacksSinceFetch).toBe(0);

    state = searchReducer(state, {
      type: 'LAST_FEEDBACK_RECEIVED',
      event: event({ feedback_type: 'LESS', concept: 'sleeves' }),
      sessionToken: QUERY_ID,
    });
    expect(state.undoStage).toBe('preview');
    expect(selectUndoPreview(state)).toBe('LESS sleeves');
  });

  it('hides the bar for aesthetic events and never drops a confirmation mid-flight', () => {
    const aestheticOnly = searchReducer(session(), {
      type: 'LAST_FEEDBACK_RECEIVED',
      event: event({ aesthetic: 'formal' }),
      sessionToken: QUERY_ID,
    });
    expect(aestheticOnly.undoStage).toBe('hidden');
    expect(selectUndoPreview(aestheticOnly)).toBeNull();

    const confirming = run(
      session(),
      { type: 'LAST_FEEDBACK_RECEIVED', event: event(), sessionToken: QUERY_ID },
      { type: 'UNDO_REQUEST' },
      { type: 'LAST_FEEDBACK_RECEIVED', event: null, sessionToken: QUERY_ID },
    );
    expect(confirming.undoStage).toBe('confirming');
  });

  it('reopens the confirmation when undo fails', () => {
    const failed = run(
      session(),
      { type: 'LAST_FEEDBACK_RECEIVED', event: event(), sessionToken: QUERY_ID },
      { type: 'UNDO_REQUEST' },
      { type: 'UNDO_START', sessionToken: QUERY_ID },
      { type: 'UNDO_ERROR', sessionToken: QUERY_ID },
    );
    expect(failed.undoStage).toBe('confirming');
    expect(failed.status).toEqual({ kind: 'idle' });
  });

  it('ignores a cancel during undo and never reopens a settled confirmation', () => {
    const undoing = run(
      session(),
      { type: 'LAST_FEEDBACK_RECEIVED', event: event(), sessionToken: QUERY_ID },
      { type: 'UNDO_REQUEST' },
      { type: 'UNDO_START', sessionToken: QUERY_ID },
    );
    expect(searchReducer(undoing, { type: 'UNDO_CANCEL' }).undoStage).toBe('undoing');

    const settled = searchReducer(undoing, {
      type: 'UNDO_SUCCESS', pool: [], sessionToken: QUERY_ID,
    });
    expect(searchReducer(settled, { type: 'UNDO_ERROR', sessionToken: QUERY_ID }).undoStage).toBe('hidden');
  });

  it('previews a visual tap with just the product name', () => {
    const state = run(
      session(),
      { type: 'VISUAL_FEEDBACK_SUCCESS', pool: pool('u2'), eventsCount: 1, fetchMore: false },
      { type: 'LAST_FEEDBACK_RECEIVED', event: event({ item_url: 'u2' }), sessionToken: QUERY_ID },
    );
    expect(selectUndoPreview(state)).toBe('MORE like `Blue linen shirt`');
  });
});

describe('stamped responses', () => {
  it('ignores a late undo preview from another query', () => {
    const active = session();
    const stale = searchReducer(active, {
      type: 'LAST_FEEDBACK_RECEIVED', event: event(), sessionToken: 'rs_session_99',
    });
    expect(stale).toBe(active);
    expect(stale.lastFeedback).toBeNull();
    expect(stale.undoStage).toBe('hidden');

    const current = searchReducer(active, {
      type: 'LAST_FEEDBACK_RECEIVED', event: event(), sessionToken: QUERY_ID,
    });
    expect(current.lastFeedback).toEqual(event());
    expect(current.undoStage).toBe('preview');
  });

  it('ignores late undo and profile responses from another query', () => {
    const started = run(
      session(),
      { type: 'LAST_FEEDBACK_RECEIVED', event: event(), sessionToken: QUERY_ID },
      { type: 'UNDO_REQUEST' },
    );

    expect(searchReducer(started, { type: 'UNDO_START', sessionToken: 'rs_session_99' })).toBe(started);
    const undoing = searchReducer(started, { type: 'UNDO_START', sessionToken: QUERY_ID });
    expect(selectUndoing(undoing)).toBe(true);
    expect(searchReducer(undoing, { type: 'UNDO_SUCCESS', pool: pool('u9'), sessionToken: 'rs_session_99' })).toBe(undoing);
    expect(searchReducer(undoing, { type: 'UNDO_ERROR', sessionToken: 'rs_session_99' })).toBe(undoing);

    const profiling = searchReducer(session(), { type: 'PROFILE_LOAD_START' });
    expect(searchReducer(profiling, {
      type: 'PROFILE_LOAD_SUCCESS', profile: profile(), sessionToken: 'rs_session_99',
    })).toBe(profiling);
    expect(searchReducer(profiling, {
      type: 'PROFILE_LOAD_ERROR', message: 'no vectors', sessionToken: 'rs_session_99',
    })).toBe(profiling);
  });
});

describe('trait profile state', () => {
  it('records a load, keeps stale axes on failure, and clears on request', () => {
    const nextProfile = profile();
    let state = run(
      session(),
      { type: 'PROFILE_LOAD_START' },
      { type: 'PROFILE_LOAD_SUCCESS', profile: nextProfile, sessionToken: QUERY_ID },
    );
    expect(state.traitProfile).toBe(nextProfile);
    expect(state.profileError).toBeNull();
    expect(state.profileLoading).toBe(false);

    state = searchReducer(state, {
      type: 'PROFILE_LOAD_ERROR', message: 'no vectors', sessionToken: QUERY_ID,
    });
    expect(state.profileError).toBe('no vectors');
    expect(state.traitProfile).toBe(nextProfile);
    expect(state.profileLoading).toBe(false);

    state = searchReducer(state, { type: 'SCRAPE_SUCCESS', pool: [], sessionToken: 'rs_session_9', uploadToken: null });
    expect(state.traitProfile).toBeNull();
    expect(state.profileError).toBeNull();
  });
});

describe('selectBusy', () => {
  it('covers loading, undo and profile requests only', () => {
    const idle = session();
    expect(selectBusy(idle)).toBe(false);
    expect(selectBusy(searchReducer(idle, { type: 'SCRAPE_START' }))).toBe(true);
    expect(selectBusy(searchReducer(idle, { type: 'RERANK_START', fetchMore: false }))).toBe(true);
    expect(selectBusy(searchReducer(idle, {
      type: 'UNDO_START', sessionToken: QUERY_ID,
    }))).toBe(true);

    const profiling = searchReducer(idle, { type: 'PROFILE_LOAD_START' });
    expect(selectBusy(profiling)).toBe(true);
    expect(selectBusy(searchReducer(profiling, {
      type: 'PROFILE_LOAD_SUCCESS', profile: profile(), sessionToken: QUERY_ID,
    }))).toBe(false);
    expect(selectBusy(searchReducer(profiling, {
      type: 'PROFILE_LOAD_ERROR', message: 'no vectors', sessionToken: QUERY_ID,
    }))).toBe(false);
  });
});
