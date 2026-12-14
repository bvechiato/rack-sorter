import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { analyzeFile, fetchInitial, fetchLastFeedback, rerankBatch, searchKeyword } from '../../src/api';
import { useActions } from '../../src/state/actions';
import { StateProvider, useStore } from '../../src/state/store';
import type { AppState } from '../../src/state/store';

vi.mock('../../src/api', () => ({
  analyzeFile: vi.fn(),
  fetchInitial: vi.fn(),
  searchKeyword: vi.fn(),
  fetchTraitProfile: vi.fn(),
  fetchLastFeedback: vi.fn(),
  rerankBatch: vi.fn(),
  undoFeedback: vi.fn(),
}));

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

type Api = { state: AppState; actions: ReturnType<typeof useActions> };

function Probe({ onReady }: { onReady: (api: Api) => void }) {
  const { state } = useStore();
  const actions = useActions();
  onReady({ state, actions });
  return null;
}

describe('StateProvider wiring', () => {
  let container: HTMLDivElement;
  let root: Root;
  let api: Api;

  beforeEach(() => {
    localStorage.clear();
    container = document.createElement('div');
    document.body.appendChild(container);
    root = createRoot(container);
    act(() => {
      root.render(
        <StateProvider>
          <Probe onReady={value => { api = value; }} />
        </StateProvider>,
      );
    });
    vi.mocked(fetchLastFeedback).mockResolvedValue(null);
    vi.mocked(searchKeyword).mockResolvedValue({ pool: [], token: 'rs_session_11' });
    vi.mocked(fetchInitial).mockResolvedValue({ pool: [], token: 'rs_session_12' });
    vi.mocked(rerankBatch).mockResolvedValue({ pool: [], token: 'rs_session_11' });
  });

  afterEach(() => {
    const activeRoot = root;
    act(() => activeRoot.unmount());
    container.remove();
    vi.clearAllMocks();
  });

  it('runs a command against state dispatched earlier in the same session', async () => {
    await expect(api.actions.search()).rejects.toThrow(
      'Please provide or parse a lookup keyword first.',
    );

    act(() => api.actions.setConfirmedKeyword('striped'));
    await act(async () => { await api.actions.search(); });
    expect(api.state.analysis.mode).toBe('keyword');
  });

  it('persists filter and keyword changes through the provider effects', () => {
    act(() => api.actions.toggleSize('S'));
    act(() => api.actions.setConfirmedKeyword('boho'));

    expect(JSON.parse(localStorage.getItem('rs_size_id') ?? 'null')).toEqual(['S']);
    expect(localStorage.getItem('rs_keyword')).toBe('boho');
  });

  it('runs a keyword search with no upload and keys the session by query id', async () => {
    act(() => api.actions.setConfirmedKeyword('striped'));

    await act(async () => {
      await api.actions.search();
    });

    expect(searchKeyword).toHaveBeenCalledWith({
      keyword: 'striped',
      selectedSizes: '',
      selectedCategory: 'See all',
      selectedColors: '',
      maxPrice: '',
      selectedConditions: '',
    });
    expect(fetchInitial).not.toHaveBeenCalled();
    expect(api.state.analysis.mode).toBe('keyword');
    expect(api.state.search.sessionToken).toBe('rs_session_11');
    expect(api.state.search.uploadToken).toBeNull();
  });

  it('does not let an upload finishing in keyword mode leak into the keyword session', async () => {
    act(() => api.actions.setConfirmedKeyword('striped'));
    await act(async () => {
      await api.actions.search();
    });

    vi.mocked(analyzeFile).mockResolvedValueOnce({
      token: 'rs_upload_7',
      analysis: {
        archetype: 'floral',
        classified_tags: ['floral'],
        colour_archetype: '',
        colour_classified_tags: [],
        category_archetype: '',
      },
    });
    await act(async () => {
      await api.actions.analyzeImage(new File(['x'], 'shirt.jpg', { type: 'image/jpeg' }));
    });

    expect(api.state.analysis.uploadToken).toBe('rs_upload_7');
    expect(api.state.analysis.mode).toBe('keyword');
    expect(api.state.search.sessionToken).toBe('rs_session_11');
    expect(api.state.search.uploadToken).toBeNull();

    await act(async () => {
      await api.actions.submitFeedback('u1', 'MORE');
    });

    expect(rerankBatch).toHaveBeenCalledWith(expect.any(Object), 'rs_session_11');
    expect(fetchInitial).not.toHaveBeenCalled();
  });
});
