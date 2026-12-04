import { describe, expect, it } from 'vitest';
import { analysisReducer, initialAnalysisState } from '../../src/state/analysis';
import type { AnalysisAction, AnalysisState } from '../../src/state/analysis';

function run(state: AnalysisState, ...actions: AnalysisAction[]): AnalysisState {
  return actions.reduce(analysisReducer, state);
}

describe('analysisReducer', () => {
  it('hides stale suggestions on upload start and dedupes the success payload', () => {
    const started = analysisReducer(initialAnalysisState, { type: 'UPLOAD_START' });
    expect(started.loading).toBe(true);
    expect(started.showSuggestions).toBe(false);

    const done = analysisReducer(started, {
      type: 'UPLOAD_SUCCESS',
      uploadToken: 'rs_upload_7',
      analysis: {
        archetype: 'long sleeve',
        classified_tags: ['long sleeve', 'striped', 'long sleeve'],
        colour_archetype: 'Blue',
        colour_classified_tags: ['Blue', 'Red'],
        category_archetype: 'Tops',
      },
    });

    expect(done.loading).toBe(false);
    expect(done.uploadToken).toBe('rs_upload_7');
    expect(done.confirmedKeyword).toBe('long sleeve');
    expect(done.suggestedKeywords).toEqual(['long sleeve', 'striped']);
    expect(done.suggestedColours).toEqual(['Blue', 'Red']);
    expect(done.suggestedCategory).toBe('Tops');
    expect(done.showSuggestions).toBe(true);
  });

  it('keeps the failure in flight state clean and treats keyword edits as one transition', () => {
    const failed = run(
      initialAnalysisState,
      { type: 'UPLOAD_START' },
      { type: 'UPLOAD_FAILURE' },
    );
    expect(failed.loading).toBe(false);

    const typed = analysisReducer(failed, { type: 'KEYWORD_CHANGED', value: 'striped' });
    const selected = analysisReducer(typed, { type: 'KEYWORD_SELECTED', value: 'boho' });
    expect(selected.confirmedKeyword).toBe('boho');
  });

  it('defaults to image mode and preserves upload, keyword and suggestions on a mode change', () => {
    const typed = analysisReducer(initialAnalysisState, {
      type: 'KEYWORD_CHANGED',
      value: 'striped',
    });
    const uploaded = analysisReducer(typed, {
      type: 'UPLOAD_SUCCESS',
      uploadToken: 'rs_upload_3',
      analysis: {
        archetype: 'striped',
        classified_tags: ['striped', 'boho'],
        colour_archetype: 'Blue',
        category_archetype: 'Tops',
      },
    });
    const switched = analysisReducer(uploaded, { type: 'MODE_CHANGED', value: 'keyword' });

    expect(initialAnalysisState.mode).toBe('image');
    expect(switched).toMatchObject({
      mode: 'keyword',
      confirmedKeyword: 'striped',
      uploadToken: 'rs_upload_3',
      suggestedKeywords: ['striped', 'boho'],
      suggestedColours: ['Blue'],
      suggestedCategory: 'Tops',
      showSuggestions: true,
      loading: false,
    });

    const again = analysisReducer(switched, { type: 'MODE_CHANGED', value: 'keyword' });
    expect(again).toBe(switched);
  });

  it('hydrates the persisted mode together with the keyword', () => {
    const hydrated = analysisReducer(initialAnalysisState, {
      type: 'HYDRATE_MODE',
      mode: 'keyword',
      keyword: 'boho',
    });
    expect(hydrated).toEqual({ ...initialAnalysisState, mode: 'keyword', confirmedKeyword: 'boho' });
  });
});
