import type { FiltersState } from './filters';
import { isSearchMode, type SearchMode } from './mode';

/** Filter fields plus the chosen search mode survive a reload; results never do. */
export interface PersistedFilters {
  selectedSizes?: string[];
  maxPrice?: string;
  selectedConditions?: string[];
  mode?: SearchMode;
  keyword?: string;
}

export function readPersistedFilters(): PersistedFilters {
  const savedSizes = localStorage.getItem('rs_size_id');
  const savedPrice = localStorage.getItem('rs_max_price');
  const savedConditions = localStorage.getItem('rs_condition_id');
  const savedMode = localStorage.getItem('rs_search_mode');
  const savedKeyword = localStorage.getItem('rs_keyword');
  const result: PersistedFilters = {};

  if (savedSizes) result.selectedSizes = JSON.parse(savedSizes);
  if (savedPrice) result.maxPrice = savedPrice;
  if (savedConditions) result.selectedConditions = JSON.parse(savedConditions);
  if (isSearchMode(savedMode)) result.mode = savedMode;
  if (savedKeyword !== null) result.keyword = savedKeyword;
  return result;
}

export function writePersistedFilters(filters: FiltersState): void {
  localStorage.setItem('rs_size_id', JSON.stringify(filters.selectedSizes));
  localStorage.setItem('rs_max_price', filters.maxPrice);
  localStorage.setItem('rs_condition_id', JSON.stringify(filters.selectedConditions));
}

export function writePersistedSearch(mode: SearchMode, keyword: string): void {
  localStorage.setItem('rs_search_mode', mode);
  localStorage.setItem('rs_keyword', keyword);
}
