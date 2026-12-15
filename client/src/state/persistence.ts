import type { FiltersState } from './filters';

/** Filter fields plus the chosen search mode survive a reload; results never do. */
interface PersistedFilters {
  selectedSizes?: string[];
  maxPrice?: string;
  selectedConditions?: string[];
  excludedBrands?: string[];
  keyword?: string;
}

export function readPersistedFilters(): PersistedFilters {
  const savedSizes = localStorage.getItem('rs_size_id');
  const savedPrice = localStorage.getItem('rs_max_price');
  const savedConditions = localStorage.getItem('rs_condition_id');
  const savedExcludedBrands = localStorage.getItem('rs_excluded_brands');
  const savedKeyword = localStorage.getItem('rs_keyword');
  const result: PersistedFilters = {};

  if (savedSizes) result.selectedSizes = JSON.parse(savedSizes);
  if (savedPrice) result.maxPrice = savedPrice;
  if (savedConditions) result.selectedConditions = JSON.parse(savedConditions);
  if (savedExcludedBrands) {
    const parsed: unknown = JSON.parse(savedExcludedBrands);
    if (Array.isArray(parsed)) {
      result.excludedBrands = parsed.filter((v): v is string => typeof v === 'string' && v.trim().length > 0);
    }
  }
  if (savedKeyword !== null) result.keyword = savedKeyword;
  return result;
}

export function writePersistedFilters(filters: FiltersState): void {
  localStorage.setItem('rs_size_id', JSON.stringify(filters.selectedSizes));
  localStorage.setItem('rs_max_price', filters.maxPrice);
  localStorage.setItem('rs_condition_id', JSON.stringify(filters.selectedConditions));
  localStorage.setItem('rs_excluded_brands', JSON.stringify(filters.excludedBrands));
}

export function writePersistedSearch(keyword: string): void {
  localStorage.setItem('rs_keyword', keyword);
}
