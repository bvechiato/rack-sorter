import { beforeEach, describe, expect, it } from 'vitest';
import { initialSearchState } from './search';
import { appReducer, createInitialState } from './store';
import type { TraitProfile } from './types';

beforeEach(() => localStorage.clear());

describe('root store', () => {
  it('fans one analysis result out to filters and the panel', () => {
    const state = appReducer(createInitialState(), {
      type: 'UPLOAD_SUCCESS',
      uploadId: 1,
      analysis: {
        archetype: 'striped',
        colour_archetype: 'Blue',
        category_archetype: 'Tops',
      },
    });

    expect(state.filters.selectedCategory).toBe('Tops');
    expect(state.filters.selectedColors).toEqual(['Blue']);
    expect(state.ui.preferencesOpen).toBe(true);
  });

  it('does not close a panel the user already opened', () => {
    const opened = appReducer(createInitialState(), { type: 'TOGGLE_PREFERENCES' });
    const uploaded = appReducer(opened, {
      type: 'UPLOAD_SUCCESS',
      uploadId: 1,
      analysis: { archetype: 'striped' },
    });
    expect(uploaded.ui.preferencesOpen).toBe(true);
  });

  it('hydrates persisted filters and mode but keeps session-only fields at their defaults', () => {
    localStorage.setItem('rs_size_id', JSON.stringify(['S']));
    localStorage.setItem('rs_search_mode', 'keyword');
    localStorage.setItem('rs_keyword', 'boho');
    const state = createInitialState();

    expect(state.filters.selectedSizes).toEqual(['S']);
    expect(state.filters.selectedCategory).toBe('See all');
    expect(state.filters.selectedColors).toEqual([]);
    expect(state.analysis.mode).toBe('keyword');
    expect(state.analysis.confirmedKeyword).toBe('boho');
    expect(state.search).toBe(initialSearchState);
    expect(state.savedSearches).toEqual({});
  });

  it('keeps a late upload in analysis without attaching it to the keyword session', () => {
    const keyword = appReducer(createInitialState(), { type: 'MODE_CHANGED', value: 'keyword' });
    const scraped = appReducer(keyword, {
      type: 'SCRAPE_SUCCESS', pool: [], queryId: 7, uploadId: null,
    });
    const uploaded = appReducer(scraped, {
      type: 'UPLOAD_SUCCESS',
      uploadId: 4,
      analysis: { archetype: 'floral' },
    });

    expect(uploaded.analysis.uploadId).toBe(4);
    expect(uploaded.search.queryId).toBe(7);
    expect(uploaded.search.uploadId).toBeNull();
  });

  it('switches tabs without discarding either mode\'s results or steering', () => {
    let image = appReducer(createInitialState(), {
      type: 'UPLOAD_SUCCESS',
      uploadId: 1,
      analysis: { archetype: 'striped', classified_tags: ['striped'] },
    });
    image = appReducer(image, {
      type: 'SCRAPE_SUCCESS', pool: [], queryId: 5, uploadId: 1,
    });
    image = appReducer(image, {
      type: 'AESTHETIC_SUCCESS',
      pool: [], eventsCount: 1, fetchMore: false, phrase: 'formal', active: false,
    });
    image = appReducer(image, {
      type: 'TRAIT_FEEDBACK_SUCCESS',
      pool: [], eventsCount: 1, fetchMore: false, itemUrl: 'u1', concept: 'fit', feedbackType: 'MORE',
    });
    expect(image.search.traitPicks.u1).toEqual({ fit: 'MORE' });

    const keyword = appReducer(image, { type: 'MODE_CHANGED', value: 'keyword' });
    expect(keyword.analysis.mode).toBe('keyword');
    expect(keyword.analysis.confirmedKeyword).toBe('striped');
    expect(keyword.analysis.uploadId).toBe(1);
    expect(keyword.analysis.suggestedKeywords).toEqual(['striped']);
    expect(keyword.search).toBe(initialSearchState);
    expect(keyword.savedSearches.image).toBe(image.search);
    expect(keyword.savedSearches.keyword).toBeUndefined();

    const keywordScrape = appReducer(keyword, {
      type: 'SCRAPE_SUCCESS', pool: [], queryId: 6, uploadId: null,
    });
    const keywordSteered = appReducer(keywordScrape, {
      type: 'AESTHETIC_SUCCESS',
      pool: [], eventsCount: 1, fetchMore: false, phrase: 'boho', active: false,
    });

    const backToImage = appReducer(keywordSteered, { type: 'MODE_CHANGED', value: 'image' });
    expect(backToImage.savedSearches.keyword).toBe(keywordSteered.search);
    expect(backToImage.search).toBe(image.search);
    expect(backToImage.search.queryId).toBe(5);
    expect(backToImage.search.uploadId).toBe(1);
    expect(backToImage.search.aesthetics).toEqual(['formal']);
    expect(backToImage.search.traitPicks.u1).toEqual({ fit: 'MORE' });

    const backToKeyword = appReducer(backToImage, { type: 'MODE_CHANGED', value: 'keyword' });
    expect(backToKeyword.savedSearches.image).toBe(image.search);
    expect(backToKeyword.search).toBe(keywordSteered.search);
    expect(backToKeyword.search.queryId).toBe(6);
    expect(backToKeyword.search.uploadId).toBeNull();
    expect(backToKeyword.search.aesthetics).toEqual(['boho']);
  });

  it('keeps a late upload out of the keyword-mode keyword, suggestions, filters and panel', () => {
    let keyword = appReducer(createInitialState(), { type: 'MODE_CHANGED', value: 'keyword' });
    keyword = appReducer(keyword, { type: 'KEYWORD_CHANGED', value: 'boho' });
    keyword = appReducer(keyword, { type: 'SET_MAX_PRICE', value: '50' });
    keyword = appReducer(keyword, { type: 'SET_CATEGORY', value: 'Tops' });
    keyword = appReducer(keyword, {
      type: 'SCRAPE_SUCCESS', pool: [], queryId: 7, uploadId: null,
    });

    const uploaded = appReducer(keyword, {
      type: 'UPLOAD_SUCCESS',
      uploadId: 4,
      analysis: {
        archetype: 'floral',
        classified_tags: ['floral', 'boho'],
        colour_archetype: 'Red',
        category_archetype: 'Dresses',
      },
    });

    // The photo is kept for the image session, but nothing from the analysis can
    // rewrite what the keyword session was showing.
    expect(uploaded.analysis.uploadId).toBe(4);
    expect(uploaded.analysis.confirmedKeyword).toBe('boho');
    expect(uploaded.analysis.suggestedKeywords).toEqual([]);
    expect(uploaded.analysis.showSuggestions).toBe(false);
    expect(uploaded.filters.maxPrice).toBe('50');
    expect(uploaded.filters.selectedCategory).toBe('Tops');
    expect(uploaded.filters.selectedColors).toEqual([]);
    expect(uploaded.ui.preferencesOpen).toBe(false);
    expect(uploaded.search.queryId).toBe(7);
    expect(uploaded.search.uploadId).toBeNull();
  });

  it('applies stamped events to the session whose query matches, not the other tab', () => {
    const imageProfile = { axes: [] } as unknown as TraitProfile;
    const keywordProfile = { axes: [1] } as unknown as TraitProfile;

    let image = appReducer(createInitialState(), {
      type: 'UPLOAD_SUCCESS', uploadId: 1, analysis: { archetype: 'striped' },
    });
    image = appReducer(image, {
      type: 'SCRAPE_SUCCESS', pool: [], queryId: 5, uploadId: 1,
    });
    let keyword = appReducer(image, { type: 'MODE_CHANGED', value: 'keyword' });
    keyword = appReducer(keyword, { type: 'SCRAPE_SUCCESS', pool: [], queryId: 6, uploadId: null });

    // A response for the background session arrives late: it is dropped entirely.
    const stale = appReducer(keyword, {
      type: 'PROFILE_LOAD_SUCCESS', profile: imageProfile, queryId: 5,
    });
    expect(stale).toBe(keyword);
    expect(stale.savedSearches.image).toBe(image.search);

    const loaded = appReducer(keyword, {
      type: 'PROFILE_LOAD_SUCCESS', profile: keywordProfile, queryId: 6,
    });
    expect(loaded.search.traitProfile).toBe(keywordProfile);
    expect(loaded.savedSearches.image?.traitProfile).toBeNull();

    const backToImage = appReducer(loaded, { type: 'MODE_CHANGED', value: 'image' });
    expect(backToImage.search.traitProfile).toBeNull();
    const imageLoaded = appReducer(backToImage, {
      type: 'PROFILE_LOAD_SUCCESS', profile: imageProfile, queryId: 5,
    });
    expect(imageLoaded.search.traitProfile).toBe(imageProfile);
  });
});
