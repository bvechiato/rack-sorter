import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  analyzeFile,
  fetchInitial,
  fetchLastFeedback,
  fetchTraitProfile,
  rerankBatch,
  searchKeyword,
  undoFeedback,
} from '../api';
import * as commands from './commands';
import { selectSearching, selectUndoPreview } from './search';
import { appReducer, createInitialState } from './store';
import type { AppAction, AppState } from './store';

vi.mock('../api', () => ({
  analyzeFile: vi.fn(),
  fetchInitial: vi.fn(),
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

const QUERY_ID = 42;

function withUpload(uploadId = 1): AppState {
  return appReducer(createInitialState(), {
    type: 'UPLOAD_SUCCESS',
    uploadId,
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
function withSession(state: AppState = withUpload(), queryId = QUERY_ID): AppState {
  const uploadId = state.analysis.mode === 'keyword' ? null : state.analysis.uploadId;
  return appReducer(state, { type: 'SCRAPE_SUCCESS', pool: [], queryId, uploadId });
}

beforeEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
  vi.mocked(fetchLastFeedback).mockResolvedValue(null);
  vi.mocked(fetchInitial).mockResolvedValue({ pool: [], query_id: QUERY_ID } as any);
  vi.mocked(searchKeyword).mockResolvedValue({ pool: [], query_id: QUERY_ID } as any);
  vi.mocked(rerankBatch).mockResolvedValue({ pool: [] } as any);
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
      upload_id: 7,
      analysis: {
        archetype: 'long sleeve',
        classified_tags: ['long sleeve', 'striped', 'long sleeve'],
        colour_archetype: 'Blue',
        colour_classified_tags: ['Blue', 'Red'],
        category_archetype: 'Tops',
      },
    } as any);
    const h = harness();

    const pending = commands.analyzeImage(image())(h.ctx());
    expect(h.emitted[0]).toEqual({ type: 'UPLOAD_START' });
    expect(h.state.analysis.loading).toBe(true);
    await pending;

    expect(h.state.analysis.uploadId).toBe(7);
    expect(h.state.analysis.suggestedKeywords).toEqual(['long sleeve', 'striped']);
    expect(h.state.filters.selectedCategory).toBe('Tops');
    expect(h.state.filters.selectedColors).toEqual(['Blue', 'Red']);
    expect(h.state.ui.preferencesOpen).toBe(true);
    // The undo preview waits for a query: analysis alone has no query id to ask about.
    expect(h.emitted.map(action => action.type)).toEqual(['UPLOAD_START', 'UPLOAD_SUCCESS']);
    expect(fetchLastFeedback).not.toHaveBeenCalled();
  });

  it('clears loading and surfaces the real error on failure', async () => {
    vi.mocked(analyzeFile).mockRejectedValueOnce(new Error('Analysis crashed'));
    const h = harness();

    await expect(commands.analyzeImage(image())(h.ctx())).rejects.toThrow('Analysis crashed');
    expect(h.state.analysis.loading).toBe(false);
    expect(h.state.analysis.uploadId).toBeNull();
  });
});

describe('search command', () => {
  it('rejects a missing keyword, an invalid price and a missing upload in image mode', async () => {
    await expect(commands.search()(harness().ctx())).rejects.toThrow(
      'Please provide or parse a lookup keyword first.',
    );

    const keywordInImageMode = appReducer(createInitialState(), {
      type: 'KEYWORD_CHANGED',
      value: 'striped',
    });
    await expect(commands.search()(harness(keywordInImageMode).ctx())).rejects.toThrow(
      'Upload an image before searching in image mode.',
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
    expect(h.state.analysis.uploadId).toBeNull();
    expect(h.state.search.uploadId).toBeNull();
    expect(h.state.search.queryId).toBe(QUERY_ID);
    expect(h.state.search.aestheticsQueryId).toBe(QUERY_ID);
    expect(h.emitted).toContainEqual({
      type: 'SCRAPE_SUCCESS', pool: [], queryId: QUERY_ID, uploadId: null,
    });
    expect(fetchLastFeedback).toHaveBeenCalledWith(QUERY_ID);
    expect(h.emitted).toContainEqual({
      type: 'LAST_FEEDBACK_RECEIVED', event: null, queryId: QUERY_ID,
    });
  });

  it('sends the upload id in image mode and stores it in the session', async () => {
    vi.mocked(fetchInitial).mockResolvedValueOnce({ pool: [], query_id: 9 } as any);
    const h = harness(withUpload());

    await commands.search()(h.ctx());

    expect(fetchInitial).toHaveBeenCalledWith({
      keyword: 'striped',
      selectedSizes: '',
      selectedCategory: 'Tops',
      selectedColors: 'Blue,Red',
      maxPrice: '',
      selectedConditions: '',
      uploadId: 1,
    });
    expect(searchKeyword).not.toHaveBeenCalled();
    expect(h.state.search.uploadId).toBe(1);
    expect(h.state.search.queryId).toBe(9);
    expect(h.emitted).toContainEqual({
      type: 'SCRAPE_SUCCESS', pool: [], queryId: 9, uploadId: 1,
    });
    expect(fetchLastFeedback).toHaveBeenCalledWith(9);
  });

  it('keeps a late upload in analysis out of an active keyword session', async () => {
    const h = harness(withKeyword());
    await commands.search()(h.ctx());
    expect(h.state.search.uploadId).toBeNull();

    const late = harness(appReducer(h.state, {
      type: 'UPLOAD_SUCCESS',
      uploadId: 7,
      analysis: { archetype: 'floral', classified_tags: ['floral'] },
    }));
    expect(late.state.analysis.uploadId).toBe(7);
    expect(late.state.search.uploadId).toBeNull();

    await commands.rerank('u1', 'MORE')(late.ctx());
    expect(rerankBatch).toHaveBeenCalledWith(expect.objectContaining({
      query_id: QUERY_ID,
      upload_id: undefined,
    }));
    expect(late.state.search.uploadId).toBeNull();

    await commands.search()(late.ctx());
    expect(searchKeyword).toHaveBeenCalledTimes(2);
    expect(vi.mocked(searchKeyword).mock.calls[1][0]).not.toHaveProperty('uploadId');
    expect(fetchInitial).not.toHaveBeenCalled();
  });

  it('keeps the scraping status until the request settles, including a re-submit', async () => {
    let resolveFetch: ((value: any) => void) | undefined;
    vi.mocked(fetchInitial).mockReturnValueOnce(
      new Promise<any>(resolve => {
        resolveFetch = resolve;
      }),
    );
    const h = harness(withUpload());

    const pending = commands.search()(h.ctx());
    expect(selectSearching(h.state.search)).toBe(true);
    await Promise.resolve();

    resolveFetch?.({ pool: [], query_id: QUERY_ID });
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

  it('asks for a page on the third feedback event', async () => {
    const h = harness(withSession());
    for (let i = 0; i < 3; i += 1) {
      await commands.rerank(`u${i}`, 'MORE')(h.ctx());
    }

    expect(rerankBatch).toHaveBeenCalledTimes(3);
    expect(vi.mocked(rerankBatch).mock.calls[2][0]).toMatchObject({
      query_id: QUERY_ID,
      upload_id: 1,
      fetch_more: true,
    });
    expect(h.state.search.feedbacksSinceFetch).toBe(0);
  });

  it('derives the aesthetic switch from current state, so tapping an active chip removes it', async () => {
    const h = harness(withSession());
    await commands.toggleAesthetic(' Formal ')(h.ctx());
    expect(h.state.search.aesthetics).toEqual(['Formal']);
    expect(vi.mocked(rerankBatch).mock.calls[0][0]).toMatchObject({
      query_id: QUERY_ID,
      upload_id: 1,
      feedback: [{ aesthetic: 'Formal', feedback_type: 'MORE' }],
    });

    await commands.toggleAesthetic('formal')(h.ctx());
    expect(h.state.search.aesthetics).toEqual([]);
    expect(vi.mocked(rerankBatch).mock.calls[1][0]).toMatchObject({
      feedback: [{ aesthetic: 'formal', feedback_type: 'LESS' }],
    });
  });

  it('scopes feedback to the session upload id, not the shared analysis upload', async () => {
    const h = harness(appReducer(withUpload(), {
      type: 'SCRAPE_SUCCESS', pool: [], queryId: QUERY_ID, uploadId: 2,
    }));

    await commands.rerank('u1', 'MORE')(h.ctx());

    expect(h.state.analysis.uploadId).toBe(1);
    expect(h.state.search.uploadId).toBe(2);
    expect(rerankBatch).toHaveBeenCalledWith(expect.objectContaining({
      query_id: QUERY_ID,
      upload_id: 2,
    }));
    expect(fetchLastFeedback).toHaveBeenCalledWith(QUERY_ID);
  });

  it('omits the upload id and scopes the preview to the query in keyword mode', async () => {
    const h = harness(withSession(withKeyword()));

    await commands.rerank('u1', 'MORE')(h.ctx());

    expect(rerankBatch).toHaveBeenCalledWith({
      query_id: QUERY_ID,
      upload_id: undefined,
      feedback: [{ item_url: 'u1', feedback_type: 'MORE', concept: null }],
      fetch_more: false,
    });
    expect(fetchLastFeedback).toHaveBeenCalledWith(QUERY_ID);
    expect(h.emitted).toContainEqual({
      type: 'LAST_FEEDBACK_RECEIVED', event: null, queryId: QUERY_ID,
    });
  });

  it('keeps a server-provided undo preview and excludes aesthetic events', async () => {
    const h = harness(withSession());
    vi.mocked(fetchLastFeedback).mockResolvedValueOnce({
      item_url: 'u1',
      feedback_type: 'LESS',
      concept: 'sleeves',
    } as any);
    await commands.fetchLastFeedback({ queryId: QUERY_ID, uploadId: 1 })(h.ctx());
    expect(fetchLastFeedback).toHaveBeenCalledWith(QUERY_ID);
    expect(selectUndoPreview(h.state.search)).toBe('LESS sleeves');

    const aesthetic = harness(withSession());
    vi.mocked(fetchLastFeedback).mockResolvedValueOnce({
      item_url: 'global',
      feedback_type: 'MORE',
      aesthetic: 'formal',
    } as any);
    await commands.fetchLastFeedback({ queryId: QUERY_ID, uploadId: 1 })(aesthetic.ctx());
    expect(aesthetic.state.search.undoStage).toBe('hidden');
    expect(selectUndoPreview(aesthetic.state.search)).toBeNull();
  });
});

describe('undo command', () => {
  it('never fetches a page and gives back the cadence slot', async () => {
    const h = harness(withSession());
    await commands.rerank('u1', 'MORE')(h.ctx());
    await commands.rerank('u2', 'MORE')(h.ctx());
    expect(h.state.search.feedbacksSinceFetch).toBe(2);

    vi.mocked(undoFeedback).mockResolvedValueOnce({ pool: [] } as any);
    await commands.confirmUndo()(h.ctx());

    expect(undoFeedback).toHaveBeenCalledWith({
      query_id: QUERY_ID,
      upload_id: 1,
      fetch_more: false,
    });
    expect(h.state.search.feedbacksSinceFetch).toBe(1);
    expect(h.state.search.undoStage).toBe('hidden');
    expect(h.emitted).toContainEqual({ type: 'UNDO_START', queryId: QUERY_ID });
    expect(h.emitted).toContainEqual({
      type: 'UNDO_SUCCESS', pool: [], queryId: QUERY_ID,
    });
  });

  it('clamps the cadence counter at zero and reopens confirmation on failure', async () => {
    const h = harness(withSession());
    vi.mocked(undoFeedback).mockResolvedValueOnce({ pool: [] } as any);
    await commands.confirmUndo()(h.ctx());
    expect(h.state.search.feedbacksSinceFetch).toBe(0);

    const failed = harness(withSession());
    vi.mocked(undoFeedback).mockRejectedValueOnce(new Error('undo broke'));
    await expect(commands.confirmUndo()(failed.ctx())).rejects.toThrow('undo broke');
    expect(failed.state.search.undoStage).toBe('confirming');
    expect(failed.state.search.status).toEqual({ kind: 'idle' });
    expect(failed.emitted).toContainEqual({
      type: 'UNDO_START', queryId: QUERY_ID,
    });
    expect(failed.emitted).toContainEqual({ type: 'UNDO_ERROR', queryId: QUERY_ID });
  });

  it('undoes by query id with no upload in keyword mode', async () => {
    const h = harness(withSession(withKeyword()));
    vi.mocked(undoFeedback).mockResolvedValueOnce({ pool: [] } as any);

    await commands.confirmUndo()(h.ctx());

    expect(undoFeedback).toHaveBeenCalledWith({
      query_id: QUERY_ID,
      upload_id: undefined,
      fetch_more: false,
    });
    expect(fetchLastFeedback).toHaveBeenCalledWith(QUERY_ID);
  });
});

describe('trait profile command', () => {
  it('opening the sheet loads the debug radar in the same command', async () => {
    const profile = { axes: [] } as any;
    vi.mocked(fetchTraitProfile).mockResolvedValueOnce(profile);
    const h = harness(withSession());

    await commands.openTraitSheet('u1')(h.ctx());
    expect(h.state.ui.traitSheetUrl).toBe('u1');
    expect(fetchTraitProfile).toHaveBeenCalledWith(QUERY_ID, 1, 'u1');
    expect(h.state.search.traitProfile).toBe(profile);
    expect(h.emitted).toContainEqual({ type: 'PROFILE_LOAD_START' });
    expect(h.emitted).toContainEqual({
      type: 'PROFILE_LOAD_SUCCESS', profile, queryId: QUERY_ID,
    });
  });

  it('loads the profile by query id in keyword mode without an upload', async () => {
    const profile = { axes: [] } as any;
    vi.mocked(fetchTraitProfile).mockResolvedValueOnce(profile);
    const h = harness(withSession(withKeyword()));

    await commands.loadTraitProfile()(h.ctx());

    expect(fetchTraitProfile).toHaveBeenCalledWith(QUERY_ID, null, undefined);
    expect(h.state.search.traitProfile).toBe(profile);
    expect(h.emitted).toContainEqual({
      type: 'PROFILE_LOAD_SUCCESS', profile, queryId: QUERY_ID,
    });
  });

  it('stamps a profile failure with the active query and clears the loading flag', async () => {
    vi.mocked(fetchTraitProfile).mockRejectedValueOnce(new Error('no vectors'));
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const h = harness(withSession());

    await commands.loadTraitProfile()(h.ctx());

    warn.mockRestore();
    expect(h.emitted).toContainEqual({
      type: 'PROFILE_LOAD_ERROR', message: 'no vectors', queryId: QUERY_ID,
    });
    expect(h.state.search.profileError).toBe('no vectors');
    expect(h.state.search.profileLoading).toBe(false);
  });

  it('stamps the preview and profile emitted by applying trait picks', async () => {
    const profile = { axes: [] } as any;
    vi.mocked(fetchTraitProfile).mockResolvedValueOnce(profile);
    const h = harness(withSession());

    await commands.applyTraitPicks('u1', { fit: 'MORE' })(h.ctx());

    expect(h.emitted).toContainEqual({
      type: 'LAST_FEEDBACK_RECEIVED', event: null, queryId: QUERY_ID,
    });
    expect(h.emitted).toContainEqual({
      type: 'PROFILE_LOAD_SUCCESS', profile, queryId: QUERY_ID,
    });
    expect(h.state.search.traitProfile).toBe(profile);
  });
});

describe('root state', () => {
  it('hydrates persisted filters, mode and keyword', () => {
    localStorage.setItem('rs_size_id', JSON.stringify(['S']));
    localStorage.setItem('rs_search_mode', 'keyword');
    localStorage.setItem('rs_keyword', 'boho');
    const state = createInitialState();

    expect(state.filters.selectedSizes).toEqual(['S']);
    expect(state.filters.selectedCategory).toBe('See all');
    expect(state.filters.selectedColors).toEqual([]);
    expect(state.analysis.mode).toBe('keyword');
    expect(state.analysis.confirmedKeyword).toBe('boho');
    expect(state.search.queryId).toBeNull();
    expect(state.savedSearches).toEqual({});
  });
});
