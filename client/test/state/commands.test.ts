import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  analyzeFile,
  fetchInitial,
  fetchLastFeedback,
  fetchMore,
  fetchTraitProfile,
  rerankBatch,
  searchKeyword,
  undoFeedback,
} from '../../src/api';
import * as commands from '../../src/state/commands';
import { selectSearching, selectUndoPreview } from '../../src/state/search';
import { appReducer, createInitialState } from '../../src/state/store';
import type { AppAction, AppState } from '../../src/state/store';
import type { TraitProfile } from '../../src/state/types';
import type { components } from '../../src/types/api';

type SessionResponse = components['schemas']['SessionResponse'];

vi.mock('../../src/api', () => ({
  analyzeFile: vi.fn(),
  fetchInitial: vi.fn(),
  fetchMore: vi.fn(),
  searchKeyword: vi.fn(),
  fetchTraitProfile: vi.fn(),
  fetchLastFeedback: vi.fn(),
  rerankBatch: vi.fn(),
  undoFeedback: vi.fn(),
}));

/** Commands are tested against the real root reducer, but without mounting React. */
function harness(initial: AppState = createInitialState()) {
  let state = initial;
  const emitted: AppAction[] = [];
  const dispatch = (action: AppAction) => {
    emitted.push(action);
    state = appReducer(state, action);
  };
  return {
    emitted,
    get state() {
      return state;
    },
    ctx: () => ({ state, dispatch }),
  };
}

const QUERY_ID = 'rs_session_42';

function withUpload(uploadToken = 'rs_upload_1'): AppState {
  return appReducer(createInitialState(), {
    type: 'UPLOAD_SUCCESS',
    uploadToken,
    analysis: {
      archetype: 'striped',
      classified_tags: ['striped', 'striped'],
      colour_archetype: 'Blue',
      colour_classified_tags: ['Blue', 'Red'],
      category_archetype: 'Tops',
    },
  });
}

/** A keyword-only session: no upload, explicit keyword mode, no search results yet. */
function withKeyword(): AppState {
  const switched = appReducer(createInitialState(), { type: 'MODE_CHANGED', value: 'keyword' });
  return appReducer(switched, { type: 'KEYWORD_CHANGED', value: 'striped' });
}

/** Feedback and undo are query-scoped, so every command test starts from a scrape. */
function withSession(state: AppState = withUpload(), sessionToken = QUERY_ID): AppState {
  const uploadToken = state.analysis.mode === 'keyword' ? null : state.analysis.uploadToken;
  return appReducer(state, { type: 'SCRAPE_SUCCESS', pool: [], sessionToken, uploadToken });
}

beforeEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
  vi.mocked(fetchLastFeedback).mockResolvedValue(null);
  vi.mocked(fetchInitial).mockResolvedValue({ pool: [], token: QUERY_ID });
  vi.mocked(fetchMore).mockResolvedValue({ added: 5, exhausted: false });
  vi.mocked(searchKeyword).mockResolvedValue({ pool: [], token: QUERY_ID });
  vi.mocked(rerankBatch).mockResolvedValue({ pool: [], token: QUERY_ID });
});

describe('analyzeImage command', () => {
  const image = () => new File(['x'], 'shirt.jpg', { type: 'image/jpeg' });

  it('rejects invalid files before emitting any state change', async () => {
    const h = harness();
    await expect(
      commands.analyzeImage(new File(['x'], 'notes.txt', { type: 'text/plain' }))(h.ctx()),
    ).rejects.toThrow('Please choose an image file.');
    await expect(
      commands.analyzeImage(new File([new Uint8Array(10 * 1024 * 1024 + 1)], 'big.jpg', { type: 'image/jpeg' }))(h.ctx()),
    ).rejects.toThrow('Image is too large (max 10 MB).');

    expect(analyzeFile).not.toHaveBeenCalled();
    expect(h.emitted).toEqual([]);
  });

  it('starts before the request and fans the result out across the root state', async () => {
    vi.mocked(analyzeFile).mockResolvedValueOnce({
      token: 'rs_upload_7',
      analysis: {
        archetype: 'long sleeve',
        classified_tags: ['long sleeve', 'striped', 'long sleeve'],
        colour_archetype: 'Blue',
        colour_classified_tags: ['Blue', 'Red'],
        category_archetype: 'Tops',
      },
    });
    const h = harness();

    const pending = commands.analyzeImage(image())(h.ctx());
    expect(h.emitted[0]).toEqual({ type: 'UPLOAD_START' });
    expect(h.state.analysis.loading).toBe(true);
    await pending;

    expect(h.state.analysis.uploadToken).toBe('rs_upload_7');
    expect(h.state.analysis.suggestedKeywords).toEqual(['long sleeve', 'striped']);
    expect(h.state.filters.selectedCategory).toBe('Tops');
    expect(h.state.filters.selectedColors).toEqual(['Blue', 'Red']);
    expect(h.state.ui.screen).toBe('setup');
    // The undo preview waits for a query: analysis alone has no query id to ask about.
    expect(h.emitted.map(action => action.type)).toEqual(['UPLOAD_START', 'UPLOAD_SUCCESS']);
    expect(fetchLastFeedback).not.toHaveBeenCalled();
  });

  it('clears loading and surfaces the real error on failure', async () => {
    vi.mocked(analyzeFile).mockRejectedValueOnce(new Error('Analysis crashed'));
    const h = harness();

    await expect(commands.analyzeImage(image())(h.ctx())).rejects.toThrow('Analysis crashed');
    expect(h.state.analysis.loading).toBe(false);
    expect(h.state.analysis.uploadToken).toBeNull();
  });
});

describe('search command', () => {
  it('rejects a missing keyword and an invalid price', async () => {
    await expect(commands.search()(harness().ctx())).rejects.toThrow(
      'Please provide or parse a lookup keyword first.',
    );

    const badPrice = appReducer(withUpload(), { type: 'SET_MAX_PRICE', value: '-5' });
    await expect(commands.search()(harness(badPrice).ctx())).rejects.toThrow(
      'Enter a valid non-negative price cap.',
    );
    expect(fetchInitial).not.toHaveBeenCalled();
  });

  it('calls the keyword endpoint with no upload field and keys the session by query id', async () => {
    const h = harness(withKeyword());

    await commands.search()(h.ctx());

    expect(searchKeyword).toHaveBeenCalledWith({
      keyword: 'striped',
      selectedSizes: '',
      selectedCategory: 'See all',
      selectedColors: '',
      maxPrice: '',
      selectedConditions: '',
    });
    expect(fetchInitial).not.toHaveBeenCalled();
    expect(h.state.analysis.uploadToken).toBeNull();
    expect(h.state.search.uploadToken).toBeNull();
    expect(h.state.search.sessionToken).toBe(QUERY_ID);
    expect(h.state.search.aestheticsSessionToken).toBe(QUERY_ID);
    expect(h.emitted).toContainEqual({
      type: 'SCRAPE_SUCCESS', pool: [], sessionToken: QUERY_ID, uploadToken: null,
    });
    expect(fetchLastFeedback).toHaveBeenCalledWith(QUERY_ID);
    expect(h.emitted).toContainEqual({
      type: 'LAST_FEEDBACK_RECEIVED', event: null, sessionToken: QUERY_ID,
    });
  });

  it('sends the upload token in image mode and stores the session token', async () => {
    vi.mocked(fetchInitial).mockResolvedValueOnce({ pool: [], token: 'rs_session_9' });
    const h = harness(withUpload());

    await commands.search()(h.ctx());

    expect(fetchInitial).toHaveBeenCalledWith({
      keyword: 'striped',
      selectedSizes: '',
      selectedCategory: 'Tops',
      selectedColors: 'Blue,Red',
      maxPrice: '',
      selectedConditions: '',
    }, 'rs_upload_1');
    expect(searchKeyword).not.toHaveBeenCalled();
    expect(h.state.search.uploadToken).toBe('rs_upload_1');
    expect(h.state.search.sessionToken).toBe('rs_session_9');
    expect(h.emitted).toContainEqual({
      type: 'SCRAPE_SUCCESS', pool: [], sessionToken: 'rs_session_9', uploadToken: 'rs_upload_1',
    });
    expect(fetchLastFeedback).toHaveBeenCalledWith('rs_session_9');
  });

  it('keeps a late upload in analysis out of an active keyword session', async () => {
    const h = harness(withKeyword());
    await commands.search()(h.ctx());
    expect(h.state.search.uploadToken).toBeNull();

    const late = harness(appReducer(h.state, {
      type: 'UPLOAD_SUCCESS',
      uploadToken: 'rs_upload_7',
      analysis: { archetype: 'floral', classified_tags: ['floral'] },
    }));
    expect(late.state.analysis.uploadToken).toBe('rs_upload_7');
    expect(late.state.search.uploadToken).toBeNull();

    await commands.rerank('u1', 'MORE')(late.ctx());
    expect(rerankBatch).toHaveBeenCalledWith({
      feedback: [{ item_url: 'u1', feedback_type: 'MORE', concept: null }],
    }, QUERY_ID);
    expect(late.state.search.uploadToken).toBeNull();

    await commands.search()(late.ctx());
    // No mode toggle: a chosen photo is inferred as an image search; keyword session isn't leaked.
    expect(fetchInitial).toHaveBeenCalled();
  });

  it('keeps the scraping status until the request settles, including a re-submit', async () => {
    let resolveFetch: ((value: SessionResponse) => void) | undefined;
    vi.mocked(fetchInitial).mockReturnValueOnce(
      new Promise<SessionResponse>(resolve => {
        resolveFetch = resolve;
      }),
    );
    const h = harness(withUpload());

    const pending = commands.search()(h.ctx());
    expect(selectSearching(h.state.search)).toBe(true);
    await Promise.resolve();

    resolveFetch?.({ pool: [], token: QUERY_ID });
    await pending;
    expect(selectSearching(h.state.search)).toBe(false);
  });

  it('passes the real fetch error through and returns to idle', async () => {
    vi.mocked(fetchInitial).mockRejectedValueOnce(new Error('Upstream 502'));
    const h = harness(withUpload());

    await expect(commands.search()(h.ctx())).rejects.toThrow('Upstream 502');
    expect(h.state.search.status).toEqual({ kind: 'idle' });
  });
});

describe('feedback commands', () => {
  it('refuses feedback until a search has created a query', async () => {
    const h = harness(withUpload());
    await expect(commands.rerank('u1', 'MORE')(h.ctx())).rejects.toThrow(
      'Run a search before giving feedback.',
    );
    await expect(commands.toggleAesthetic('formal')(h.ctx())).rejects.toThrow(
      'Run a search before giving feedback.',
    );
    await expect(commands.confirmUndo()(h.ctx())).rejects.toThrow(
      'Run a search before giving feedback.',
    );
    await expect(commands.loadTraitProfile()(h.ctx())).rejects.toThrow(
      'Run a search before giving feedback.',
    );

    expect(rerankBatch).not.toHaveBeenCalled();
    expect(undoFeedback).not.toHaveBeenCalled();
    expect(fetchTraitProfile).not.toHaveBeenCalled();
    expect(h.emitted).toEqual([]);
  });

  it('fires background fetch_more on every 2nd submission and stops when exhausted', async () => {
    const h = harness(withSession());

    await commands.rerank('u0', 'MORE')(h.ctx());
    expect(fetchMore).not.toHaveBeenCalled();
    expect(h.state.search.feedbacksSinceFetch).toBe(1);

    await commands.rerank('u1', 'MORE')(h.ctx());
    await Promise.resolve();
    expect(fetchMore).toHaveBeenCalledTimes(1);
    expect(fetchMore).toHaveBeenCalledWith(QUERY_ID);
    expect(h.state.search.feedbacksSinceFetch).toBe(0);
    expect(h.state.search.hasFreshPool).toBe(true);

    // 3rd rating consumes the fresh pool; 4th triggers another background fetch that exhausts.
    vi.mocked(fetchMore).mockResolvedValueOnce({ added: 3, exhausted: true });
    await commands.rerank('u2', 'MORE')(h.ctx());
    expect(h.state.search.hasFreshPool).toBe(false);
    await commands.rerank('u3', 'MORE')(h.ctx());
    await Promise.resolve();
    expect(fetchMore).toHaveBeenCalledTimes(2);
    expect(h.state.search.poolExhausted).toBe(true);

    // Once exhausted, further ratings never call fetch_more again.
    await commands.rerank('u4', 'MORE')(h.ctx());
    await commands.rerank('u5', 'MORE')(h.ctx());
    expect(fetchMore).toHaveBeenCalledTimes(2);
  });

  it('counts a multi-trait Tune sheet Done as one rating submission', async () => {
    vi.mocked(fetchTraitProfile).mockResolvedValue({ count: 0, mean: {}, std: {}, anchor: {} });
    const h = harness(withSession());

    await commands.applyTraitPicks('u1', { fit: 'MORE', sleeves: 'LESS' })(h.ctx());
    expect(fetchMore).not.toHaveBeenCalled();
    expect(h.state.search.feedbacksSinceFetch).toBe(1);

    await commands.applyTraitPicks('u2', { length: 'MORE' })(h.ctx());
    expect(fetchMore).toHaveBeenCalledTimes(1);
  });

  it('swallows background fetch_more failures without breaking the rating', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    vi.mocked(fetchMore).mockRejectedValueOnce(new Error('Vinted 503'));
    const h = harness(withSession());

    await commands.rerank('u0', 'MORE')(h.ctx());
    await expect(commands.rerank('u1', 'MORE')(h.ctx())).resolves.toBeUndefined();
    await Promise.resolve();

    expect(h.state.search.status).toEqual({ kind: 'idle' });
    expect(h.state.search.fetchingMore).toBe(false);
    expect(h.state.search.hasFreshPool).toBe(false);
    warn.mockRestore();
  });

  it('skips firing a duplicate fetch_more while one is already in flight', async () => {
    let resolveFetch!: (value: { added: number; exhausted: boolean }) => void;
    vi.mocked(fetchMore).mockReturnValueOnce(
      new Promise(resolve => {
        resolveFetch = resolve;
      }),
    );
    const h = harness(withSession());

    await commands.rerank('u0', 'MORE')(h.ctx());
    await commands.rerank('u1', 'MORE')(h.ctx()); // triggers in-flight fetch_more
    expect(fetchMore).toHaveBeenCalledTimes(1);
    expect(h.state.search.fetchingMore).toBe(true);

    // Submissions 3 and 4 arrive while the first fetch_more is still pending.
    await commands.rerank('u2', 'MORE')(h.ctx());
    await commands.rerank('u3', 'MORE')(h.ctx());
    expect(fetchMore).toHaveBeenCalledTimes(1);

    resolveFetch({ added: 5, exhausted: false });
    await Promise.resolve();
    expect(h.state.search.fetchingMore).toBe(false);
    expect(h.state.search.hasFreshPool).toBe(true);
  });

  it('derives the aesthetic switch from current state, so tapping an active chip removes it', async () => {
    const h = harness(withSession());
    await commands.toggleAesthetic(' Formal ')(h.ctx());
    expect(h.state.search.aesthetics).toEqual(['Formal']);
    expect(vi.mocked(rerankBatch).mock.calls[0][0]).toMatchObject({
      feedback: [{ aesthetic: 'Formal', feedback_type: 'MORE' }],
    });
    expect(vi.mocked(rerankBatch).mock.calls[0][1]).toBe(QUERY_ID);

    await commands.toggleAesthetic('formal')(h.ctx());
    expect(h.state.search.aesthetics).toEqual([]);
    expect(vi.mocked(rerankBatch).mock.calls[1][0]).toMatchObject({
      feedback: [{ aesthetic: 'formal', feedback_type: 'LESS' }],
    });
  });

  it('scopes feedback to the active session token, not the shared analysis token', async () => {
    const h = harness(appReducer(withUpload(), {
      type: 'SCRAPE_SUCCESS', pool: [], sessionToken: QUERY_ID, uploadToken: 'rs_upload_2',
    }));

    await commands.rerank('u1', 'MORE')(h.ctx());

    expect(h.state.analysis.uploadToken).toBe('rs_upload_1');
    expect(h.state.search.uploadToken).toBe('rs_upload_2');
    expect(rerankBatch).toHaveBeenCalledWith({
      feedback: [{ item_url: 'u1', feedback_type: 'MORE', concept: null }],
    }, QUERY_ID);
    expect(fetchLastFeedback).toHaveBeenCalledWith(QUERY_ID);
  });

  it('uses only the session token for feedback and preview in keyword mode', async () => {
    const h = harness(withSession(withKeyword()));

    await commands.rerank('u1', 'MORE')(h.ctx());

    expect(rerankBatch).toHaveBeenCalledWith({
      feedback: [{ item_url: 'u1', feedback_type: 'MORE', concept: null }],
    }, QUERY_ID);
    expect(fetchLastFeedback).toHaveBeenCalledWith(QUERY_ID);
    expect(h.emitted).toContainEqual({
      type: 'LAST_FEEDBACK_RECEIVED', event: null, sessionToken: QUERY_ID,
    });
  });

  it('keeps a server-provided undo preview and excludes aesthetic events', async () => {
    const h = harness(withSession());
    vi.mocked(fetchLastFeedback).mockResolvedValueOnce({
      item_url: 'u1',
      feedback_type: 'LESS',
      concept: 'sleeves',
    });
    await commands.fetchLastFeedback({ sessionToken: QUERY_ID })(h.ctx());
    expect(fetchLastFeedback).toHaveBeenCalledWith(QUERY_ID);
    expect(selectUndoPreview(h.state.search)).toBe('LESS sleeves');

    const aesthetic = harness(withSession());
    vi.mocked(fetchLastFeedback).mockResolvedValueOnce({
      item_url: 'global',
      feedback_type: 'MORE',
      aesthetic: 'formal',
    });
    await commands.fetchLastFeedback({ sessionToken: QUERY_ID })(aesthetic.ctx());
    expect(aesthetic.state.search.undoStage).toBe('hidden');
    expect(selectUndoPreview(aesthetic.state.search)).toBeNull();
  });
});

describe('undo command', () => {
  it('never fetches a page and gives back the cadence slot', async () => {
    const h = harness(withSession());
    await commands.rerank('u1', 'MORE')(h.ctx());
    expect(h.state.search.feedbacksSinceFetch).toBe(1);

    vi.mocked(undoFeedback).mockResolvedValueOnce({ pool: [], token: QUERY_ID });
    await commands.confirmUndo()(h.ctx());

    expect(undoFeedback).toHaveBeenCalledWith(QUERY_ID);
    expect(fetchMore).not.toHaveBeenCalled();
    expect(h.state.search.feedbacksSinceFetch).toBe(0);
    expect(h.state.search.undoStage).toBe('hidden');
    expect(h.emitted).toContainEqual({ type: 'UNDO_START', sessionToken: QUERY_ID });
    expect(h.emitted).toContainEqual({
      type: 'UNDO_SUCCESS', pool: [], sessionToken: QUERY_ID,
    });
  });

  it('clamps the cadence counter at zero and reopens confirmation on failure', async () => {
    const h = harness(withSession());
    vi.mocked(undoFeedback).mockResolvedValueOnce({ pool: [], token: QUERY_ID });
    await commands.confirmUndo()(h.ctx());
    expect(h.state.search.feedbacksSinceFetch).toBe(0);

    const failed = harness(withSession());
    vi.mocked(undoFeedback).mockRejectedValueOnce(new Error('undo broke'));
    await expect(commands.confirmUndo()(failed.ctx())).rejects.toThrow('undo broke');
    expect(failed.state.search.undoStage).toBe('confirming');
    expect(failed.state.search.status).toEqual({ kind: 'idle' });
    expect(failed.emitted).toContainEqual({
      type: 'UNDO_START', sessionToken: QUERY_ID,
    });
    expect(failed.emitted).toContainEqual({ type: 'UNDO_ERROR', sessionToken: QUERY_ID });
  });

  it('undoes by session token in keyword mode', async () => {
    const h = harness(withSession(withKeyword()));
    vi.mocked(undoFeedback).mockResolvedValueOnce({ pool: [], token: QUERY_ID });

    await commands.confirmUndo()(h.ctx());

    expect(undoFeedback).toHaveBeenCalledWith(QUERY_ID);
    expect(fetchLastFeedback).toHaveBeenCalledWith(QUERY_ID);
  });
});

describe('trait profile command', () => {
  it('opening the sheet loads the debug radar in the same command', async () => {
    const profile: TraitProfile = { count: 0, mean: {}, std: {}, anchor: {} };
    vi.mocked(fetchTraitProfile).mockResolvedValueOnce(profile);
    const h = harness(withSession());

    await commands.openTraitSheet('u1')(h.ctx());
    expect(h.state.ui.traitSheetUrl).toBe('u1');
    expect(fetchTraitProfile).toHaveBeenCalledWith(QUERY_ID, 'u1');
    expect(h.state.search.traitProfile).toBe(profile);
    expect(h.emitted).toContainEqual({ type: 'PROFILE_LOAD_START' });
    expect(h.emitted).toContainEqual({
      type: 'PROFILE_LOAD_SUCCESS', profile, sessionToken: QUERY_ID,
    });
  });

  it('loads the profile by session token in keyword mode without an upload', async () => {
    const profile: TraitProfile = { count: 0, mean: {}, std: {}, anchor: {} };
    vi.mocked(fetchTraitProfile).mockResolvedValueOnce(profile);
    const h = harness(withSession(withKeyword()));

    await commands.loadTraitProfile()(h.ctx());

    expect(fetchTraitProfile).toHaveBeenCalledWith(QUERY_ID, undefined);
    expect(h.state.search.traitProfile).toBe(profile);
    expect(h.emitted).toContainEqual({
      type: 'PROFILE_LOAD_SUCCESS', profile, sessionToken: QUERY_ID,
    });
  });

  it('stamps a profile failure with the active query and clears the loading flag', async () => {
    vi.mocked(fetchTraitProfile).mockRejectedValueOnce(new Error('no vectors'));
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const h = harness(withSession());

    await commands.loadTraitProfile()(h.ctx());

    warn.mockRestore();
    expect(h.emitted).toContainEqual({
      type: 'PROFILE_LOAD_ERROR', message: 'no vectors', sessionToken: QUERY_ID,
    });
    expect(h.state.search.profileError).toBe('no vectors');
    expect(h.state.search.profileLoading).toBe(false);
  });

  it('stamps the preview and profile emitted by applying trait picks', async () => {
    const profile: TraitProfile = { count: 0, mean: {}, std: {}, anchor: {} };
    vi.mocked(fetchTraitProfile).mockResolvedValueOnce(profile);
    const h = harness(withSession());

    await commands.applyTraitPicks('u1', { fit: 'MORE' })(h.ctx());

    expect(h.emitted).toContainEqual({
      type: 'LAST_FEEDBACK_RECEIVED', event: null, sessionToken: QUERY_ID,
    });
    expect(h.emitted).toContainEqual({
      type: 'PROFILE_LOAD_SUCCESS', profile, sessionToken: QUERY_ID,
    });
    expect(h.state.search.traitProfile).toBe(profile);
  });
});

describe('root state', () => {
  it('hydrates persisted filters and keyword', () => {
    localStorage.setItem('rs_size_id', JSON.stringify(['S']));
    localStorage.setItem('rs_search_mode', 'keyword');
    localStorage.setItem('rs_keyword', 'boho');
    const state = createInitialState();

    expect(state.filters.selectedSizes).toEqual(['S']);
    expect(state.filters.selectedCategory).toBe('See all');
    expect(state.filters.selectedColors).toEqual([]);
    expect(state.analysis.mode).toBe('image');
    expect(state.analysis.confirmedKeyword).toBe('boho');
    expect(state.search.sessionToken).toBeNull();
  });
});
