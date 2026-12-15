import { beforeEach, describe, expect, it } from 'vitest';
import { initialFiltersState } from '../../src/state/filters';
import { readPersistedFilters, writePersistedFilters, writePersistedSearch } from '../../src/state/persistence';

beforeEach(() => localStorage.clear());

describe('filter persistence', () => {
  it('writes sizes, price, conditions and excluded brands', () => {
    writePersistedFilters({
      ...initialFiltersState,
      selectedSizes: ['M'],
      maxPrice: '50',
      selectedConditions: ['New with tags'],
      excludedBrands: ['Shein', 'Primark'],
      selectedCategory: 'Tops',
      selectedColors: ['Red'],
    });

    expect(JSON.parse(localStorage.getItem('rs_size_id') ?? 'null')).toEqual(['M']);
    expect(localStorage.getItem('rs_max_price')).toBe('50');
    expect(JSON.parse(localStorage.getItem('rs_condition_id') ?? 'null')).toEqual([
      'New with tags',
    ]);
    expect(JSON.parse(localStorage.getItem('rs_excluded_brands') ?? 'null')).toEqual([
      'Shein',
      'Primark',
    ]);
    expect(
      Array.from({ length: localStorage.length }, (_, index) => localStorage.key(index)).sort(),
    ).toEqual(['rs_condition_id', 'rs_excluded_brands', 'rs_max_price', 'rs_size_id']);
  });

  it('reads back filters together with keyword and excluded brands', () => {
    localStorage.setItem('rs_size_id', JSON.stringify(['S']));
    localStorage.setItem('rs_max_price', '75');
    localStorage.setItem('rs_excluded_brands', JSON.stringify(['Shein']));
    localStorage.setItem('rs_search_mode', 'keyword');
    localStorage.setItem('rs_keyword', 'boho');

    expect(readPersistedFilters()).toEqual({
      selectedSizes: ['S'],
      maxPrice: '75',
      excludedBrands: ['Shein'],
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
  it('writes the keyword without touching filters or a saved mode', () => {
    writePersistedSearch('striped');

    expect(localStorage.getItem('rs_search_mode')).toBeNull();
    expect(localStorage.getItem('rs_keyword')).toBe('striped');
    expect(localStorage.getItem('rs_size_id')).toBeNull();
    expect(localStorage.getItem('rs_max_price')).toBeNull();
  });

  it('never rehydrates a query or upload session from storage', () => {
    writePersistedSearch('boho');
    localStorage.setItem('rs_query_id', '9');
    localStorage.setItem('rs_upload_id', '3');
    localStorage.setItem('rs_products', '[{"url":"u1"}]');

    expect(readPersistedFilters()).toEqual({ keyword: 'boho' });
  });
});
