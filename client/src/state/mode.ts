export type SearchMode = 'image' | 'keyword';

export const SEARCH_MODES: SearchMode[] = ['image', 'keyword'];

export function isSearchMode(value: unknown): value is SearchMode {
  return value === 'image' || value === 'keyword';
}
