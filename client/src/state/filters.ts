export const MAX_EXCLUDED_BRANDS = 20;
export const MAX_BRAND_LENGTH = 50;

export function normalizeBrandKey(value: string): string {
  return value.toLowerCase().replace(/[^a-z0-9\s]/g, '').replace(/\s+/g, ' ').trim();
}

export interface FiltersState {
  selectedSizes: string[];
  maxPrice: string;
  selectedCategory: string;
  selectedColors: string[];
  selectedConditions: string[];
  excludedBrands: string[];
  /** Analysis seeds are defaults only: a user pick wins for the rest of the session. */
  categoryTouched: boolean;
  coloursTouched: boolean;
}

export const initialFiltersState: FiltersState = {
  selectedSizes: [],
  maxPrice: '',
  selectedCategory: 'See all',
  selectedColors: [],
  selectedConditions: [],
  excludedBrands: [],
  categoryTouched: false,
  coloursTouched: false,
};

export type FiltersAction =
  | {
      type: 'HYDRATE';
      payload: Partial<Pick<FiltersState, 'selectedSizes' | 'maxPrice' | 'selectedConditions' | 'excludedBrands'>>;
    }
  | { type: 'TOGGLE_SIZE'; value: string }
  | { type: 'SET_MAX_PRICE'; value: string }
  | { type: 'SET_CATEGORY'; value: string }
  | { type: 'TOGGLE_COLOUR'; value: string }
  | { type: 'TOGGLE_CONDITION'; value: string }
  | { type: 'SEED_CATEGORY'; value: string | null }
  | { type: 'SEED_COLOURS'; values: string[] }
  | { type: 'BRAND_EXCLUSION_SUCCESS'; brand: string; excluded: boolean }
  | { type: 'CLEAR_EXCLUDED_BRANDS_SUCCESS' }
  | { type: 'CLEAR_EXCLUDED_BRANDS' }
  | { type: 'CLEAR_FILTERS' };

export function filtersReducer(state: FiltersState, action: FiltersAction): FiltersState {
  switch (action.type) {
    case 'HYDRATE':
      // Persisted values are not user picks made this session, so they leave the
      // seed guards alone.
      return { ...state, ...action.payload };

    case 'TOGGLE_SIZE':
      if (action.value === 'See all') return { ...state, selectedSizes: [] };
      return {
        ...state,
        selectedSizes: state.selectedSizes.includes(action.value)
          ? state.selectedSizes.filter(size => size !== action.value)
          : [...state.selectedSizes, action.value],
      };

    case 'SET_MAX_PRICE':
      return { ...state, maxPrice: action.value };

    case 'SET_CATEGORY':
      return { ...state, selectedCategory: action.value, categoryTouched: true };

    case 'TOGGLE_COLOUR': {
      // Any explicit colour interaction locks out later analysis seeds, including "None".
      if (action.value === 'None') return { ...state, selectedColors: [], coloursTouched: true };
      return {
        ...state,
        coloursTouched: true,
        selectedColors: state.selectedColors.includes(action.value)
          ? state.selectedColors.filter(colour => colour !== action.value)
          : [...state.selectedColors, action.value],
      };
    }

    case 'TOGGLE_CONDITION':
      return {
        ...state,
        selectedConditions: state.selectedConditions.includes(action.value)
          ? state.selectedConditions.filter(condition => condition !== action.value)
          : [...state.selectedConditions, action.value],
      };

    case 'SEED_CATEGORY':
      if (!action.value || state.categoryTouched) return state;
      return { ...state, selectedCategory: action.value };

    case 'SEED_COLOURS':
      if (state.coloursTouched) return state;
      return { ...state, selectedColors: action.values };

    case 'BRAND_EXCLUSION_SUCCESS': {
      const key = normalizeBrandKey(action.brand);
      if (!key) return state;
      if (!action.excluded) {
        return {
          ...state,
          excludedBrands: state.excludedBrands.filter(b => normalizeBrandKey(b) !== key),
        };
      }
      if (state.excludedBrands.some(b => normalizeBrandKey(b) === key)) return state;
      if (state.excludedBrands.length >= MAX_EXCLUDED_BRANDS) return state;
      return {
        ...state,
        excludedBrands: [...state.excludedBrands, action.brand.trim().slice(0, MAX_BRAND_LENGTH)],
      };
    }

    case 'CLEAR_EXCLUDED_BRANDS_SUCCESS':
    case 'CLEAR_EXCLUDED_BRANDS':
      if (state.excludedBrands.length === 0) return state;
      return { ...state, excludedBrands: [] };

    case 'CLEAR_FILTERS':
      return { ...initialFiltersState };

    default:
      return state;
  }
}
