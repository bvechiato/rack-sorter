import { beforeEach, describe, expect, it } from 'vitest';
import { initialFiltersState } from './filters';
import { readPersistedFilters, writePersistedFilters, writePersistedSearch } from './persistence';

beforeEach(() => localStorage.clear());

describe('filter persistence', () => {
  it('writes only sizes, price and conditions', () => {
    writePersistedFilters({
      ...initialFiltersState,
      selectedSizes: ['M'],
      maxPrice: '50',
      selectedConditions: ['New with tags'],
      selectedCategory: 'Tops',
      selectedColors: ['Red'],
    });

    expect(JSON.parse(localStorage.getItem('rs_size_id') ?? 'null')).toEqual(['M']);
    expect(localStorage.getItem('rs_max_price')).toBe('50');
    expect(JSON.parse(localStorage.getItem('rs_condition_id') ?? 'null')).toEqual([
      'New with tags',
    ]);
    expect(
      Array.from({ length: localStorage.length }, (_, index) => localStorage.key(index)).sort(),
    ).toEqual(['rs_condition_id', 'rs_max_price', 'rs_size_id']);
  });

  it('reads back filters together with mode and keyword', () => {
    localStorage.setItem('rs_size_id', JSON.stringify(['S']));
    localStorage.setItem('rs_max_price', '75');
    localStorage.setItem('rs_search_mode', 'keyword');
    localStorage.setItem('rs_keyword', 'boho');

    expect(readPersistedFilters()).toEqual({
      selectedSizes: ['S'],
      maxPrice: '75',
      mode: 'keyword',
      keyword: 'boho',
    });
  });

  it('ignores an unknown saved mode but keeps even an empty keyword', () => {
    localStorage.setItem('rs_search_mode', 'voice');
    expect(readPersistedFilters()).toEqual({});

    localStorage.setItem('rs_keyword', '');
    expect(readPersistedFilters()).toEqual({ keyword: '' });
  });
});

describe('search persistence', () => {
  it('writes the mode and keyword without touching filters', () => {
    writePersistedSearch('keyword', 'striped');

    expect(localStorage.getItem('rs_search_mode')).toBe('keyword');
    expect(localStorage.getItem('rs_keyword')).toBe('striped');
    expect(localStorage.getItem('rs_size_id')).toBeNull();
    expect(localStorage.getItem('rs_max_price')).toBeNull();
  });

  it('never rehydrates a query or upload session from storage', () => {
    writePersistedSearch('keyword', 'boho');
    localStorage.setItem('rs_query_id', '9');
    localStorage.setItem('rs_upload_id', '3');
    localStorage.setItem('rs_products', '[{"url":"u1"}]');

    expect(readPersistedFilters()).toEqual({ mode: 'keyword', keyword: 'boho' });
  });
});
