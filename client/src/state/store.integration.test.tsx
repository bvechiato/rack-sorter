import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { analyzeFile, fetchInitial, fetchLastFeedback, rerankBatch, searchKeyword } from '../api';
import { useActions } from './actions';
import { StateProvider, useStore } from './store';
import type { AppState } from './store';

vi.mock('../api', () => ({
  analyzeFile: vi.fn(),
  fetchInitial: vi.fn(),
  searchKeyword: vi.fn(),
  fetchTraitProfile: vi.fn(),
  fetchLastFeedback: vi.fn(),
  rerankBatch: vi.fn(),
  undoFeedback: vi.fn(),
}));

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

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
    vi.mocked(searchKeyword).mockResolvedValue({ pool: [], query_id: 11 } as any);
    vi.mocked(fetchInitial).mockResolvedValue({ pool: [], query_id: 12 } as any);
    vi.mocked(rerankBatch).mockResolvedValue({ pool: [] } as any);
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
    await expect(api.actions.search()).rejects.toThrow(
      'Upload an image before searching in image mode.',
    );
  });

  it('persists filter, mode and keyword changes through the provider effects', () => {
    act(() => api.actions.toggleSize('S'));
    act(() => api.actions.setMode('keyword'));
    act(() => api.actions.setConfirmedKeyword('boho'));

    expect(JSON.parse(localStorage.getItem('rs_size_id') ?? 'null')).toEqual(['S']);
    expect(localStorage.getItem('rs_search_mode')).toBe('keyword');
    expect(localStorage.getItem('rs_keyword')).toBe('boho');
  });

  it('runs a keyword search and restores each mode\'s session on tab switches', async () => {
    act(() => api.actions.setMode('keyword'));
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
    expect(api.state.search.queryId).toBe(11);
    expect(api.state.search.uploadId).toBeNull();

    act(() => api.actions.setMode('image'));
    expect(api.state.analysis.mode).toBe('image');
    expect(api.state.analysis.confirmedKeyword).toBe('striped');
    expect(api.state.search.queryId).toBeNull();
    expect(api.state.search.products).toEqual([]);
    expect(api.state.savedSearches.keyword?.queryId).toBe(11);

    act(() => api.actions.setMode('keyword'));
    expect(api.state.search.queryId).toBe(11);
    expect(api.state.search.uploadId).toBeNull();
    expect(api.state.savedSearches.image).toBeDefined();
  });

  it('does not let an upload finishing in keyword mode leak into the keyword session', async () => {
    act(() => api.actions.setMode('keyword'));
    act(() => api.actions.setConfirmedKeyword('striped'));
    await act(async () => {
      await api.actions.search();
    });

    vi.mocked(analyzeFile).mockResolvedValueOnce({
      upload_id: 7,
      analysis: { archetype: 'floral', classified_tags: ['floral'] },
    } as any);
    await act(async () => {
      await api.actions.analyzeImage(new File(['x'], 'shirt.jpg', { type: 'image/jpeg' }));
    });

    expect(api.state.analysis.uploadId).toBe(7);
    expect(api.state.analysis.mode).toBe('keyword');
    expect(api.state.search.queryId).toBe(11);
    expect(api.state.search.uploadId).toBeNull();

    await act(async () => {
      await api.actions.submitFeedback('u1', 'MORE');
    });

    expect(rerankBatch).toHaveBeenCalledWith(expect.objectContaining({
      query_id: 11,
      upload_id: undefined,
    }));
    expect(fetchInitial).not.toHaveBeenCalled();
  });
});
