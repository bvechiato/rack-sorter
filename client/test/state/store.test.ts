import { beforeEach, describe, expect, it } from 'vitest';
import { initialSearchState } from '../../src/state/search';
import { appReducer, createInitialState } from '../../src/state/store';
import type { TraitProfile } from '../../src/state/types';

beforeEach(() => localStorage.clear());

describe('root store', () => {
  it('fans one analysis result out to filters and the panel', () => {
    const state = appReducer(createInitialState(), {
      type: 'UPLOAD_SUCCESS',
      uploadToken: 'rs_upload_1',
      analysis: {
        archetype: 'striped',
        colour_archetype: 'Blue',
        category_archetype: 'Tops',
      },
    });

    expect(state.filters.selectedCategory).toBe('Tops');
    expect(state.filters.selectedColors).toEqual(['Blue']);
    expect(state.ui.screen).toBe('setup');
  });



  it('hydrates persisted filters and keyword but infers search type', () => {
    localStorage.setItem('rs_size_id', JSON.stringify(['S']));
    localStorage.setItem('rs_keyword', 'boho');
    const state = createInitialState();

    expect(state.filters.selectedSizes).toEqual(['S']);
    expect(state.filters.selectedCategory).toBe('See all');
    expect(state.filters.selectedColors).toEqual([]);
    expect(state.analysis.mode).toBe('image');
    expect(state.analysis.confirmedKeyword).toBe('boho');
    expect(state.search).toBe(initialSearchState);
  });

  it('keeps a late upload in analysis without attaching it to the keyword session', () => {
    const keyword = appReducer(createInitialState(), { type: 'MODE_CHANGED', value: 'keyword' });
    const scraped = appReducer(keyword, {
      type: 'SCRAPE_SUCCESS', pool: [], sessionToken: 'rs_session_7', uploadToken: null,
    });
    const uploaded = appReducer(scraped, {
      type: 'UPLOAD_SUCCESS',
      uploadToken: 'rs_upload_4',
      analysis: { archetype: 'floral' },
    });

    expect(uploaded.analysis.uploadToken).toBe('rs_upload_4');
    expect(uploaded.search.sessionToken).toBe('rs_session_7');
    expect(uploaded.search.uploadToken).toBeNull();
  });

  it('keeps a late upload out of the keyword-mode keyword, suggestions, filters and panel', () => {
    let keyword = appReducer(createInitialState(), { type: 'MODE_CHANGED', value: 'keyword' });
    keyword = appReducer(keyword, { type: 'KEYWORD_CHANGED', value: 'boho' });
    keyword = appReducer(keyword, { type: 'SET_MAX_PRICE', value: '50' });
    keyword = appReducer(keyword, { type: 'SET_CATEGORY', value: 'Tops' });
    keyword = appReducer(keyword, {
      type: 'SCRAPE_SUCCESS', pool: [], sessionToken: 'rs_session_7', uploadToken: null,
    });

    const uploaded = appReducer(keyword, {
      type: 'UPLOAD_SUCCESS',
      uploadToken: 'rs_upload_4',
      analysis: {
        archetype: 'floral',
        classified_tags: ['floral', 'boho'],
        colour_archetype: 'Red',
        category_archetype: 'Dresses',
      },
    });

    // The photo is kept for the image session, but nothing from the analysis can
    // rewrite what the keyword session was showing.
    expect(uploaded.analysis.uploadToken).toBe('rs_upload_4');
    expect(uploaded.analysis.confirmedKeyword).toBe('boho');
    expect(uploaded.analysis.suggestedKeywords).toEqual([]);
    expect(uploaded.analysis.showSuggestions).toBe(false);
    expect(uploaded.filters.maxPrice).toBe('50');
    expect(uploaded.filters.selectedCategory).toBe('Tops');
    expect(uploaded.filters.selectedColors).toEqual([]);
    expect(uploaded.ui.screen).toBe('empty');
    expect(uploaded.search.sessionToken).toBe('rs_session_7');
    expect(uploaded.search.uploadToken).toBeNull();
  });

  it('returns to the last results from setup without re-searching', () => {
    let state = appReducer(createInitialState(), {
      type: 'SCRAPE_SUCCESS',
      pool: [{ title: 'Item 1', url: 'u1', image_url: 'https://example.com/1.jpg', similarity_score: 0.9 }],
      sessionToken: 'rs_session_5',
      uploadToken: null,
    });
    expect(state.ui.screen).toBe('results');

    state = appReducer(state, { type: 'EDIT_SEARCH' });
    expect(state.ui.screen).toBe('setup');

    state = appReducer(state, { type: 'BACK_TO_RESULTS' });
    expect(state.ui.screen).toBe('results');
    expect(state.search.sessionToken).toBe('rs_session_5');
    expect(state.search.products).toHaveLength(1);
  });

  it('drops a profile response stamped for a different query', () => {
    const imageProfile = { axes: [] } as unknown as TraitProfile;
    const otherProfile = { axes: [1] } as unknown as TraitProfile;

    let state = appReducer(createInitialState(), {
      type: 'UPLOAD_SUCCESS', uploadToken: 'rs_upload_1', analysis: { archetype: 'striped' },
    });
    state = appReducer(state, {
      type: 'SCRAPE_SUCCESS', pool: [], sessionToken: 'rs_session_5', uploadToken: 'rs_upload_1',
    });

    // A response for another query arrives late: it is dropped entirely.
    const stale = appReducer(state, {
      type: 'PROFILE_LOAD_SUCCESS', profile: otherProfile, sessionToken: 'rs_session_6',
    });
    expect(stale).toBe(state);

    const loaded = appReducer(state, {
      type: 'PROFILE_LOAD_SUCCESS', profile: imageProfile, sessionToken: 'rs_session_5',
    });
    expect(loaded.search.traitProfile).toBe(imageProfile);
  });
});
