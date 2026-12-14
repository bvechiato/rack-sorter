import type { SearchMode } from './mode';

export interface AnalysisState {
  mode: SearchMode;
  confirmedKeyword: string;
  suggestedKeywords: string[];
  showSuggestions: boolean;
  loading: boolean;
  suggestedColours: string[];
  suggestedCategory: string | null;
  uploadToken: string | null;
}

/** The analysis payload is parsed into display-ready suggestions by the reducer. */
export interface AnalysisPayload {
  archetype: string;
  classified_tags?: string[] | null;
  colour_archetype?: string | null;
  colour_classified_tags?: string[] | null;
  category_archetype?: string | null;
}

export const initialAnalysisState: AnalysisState = {
  mode: 'image',
  confirmedKeyword: '',
  suggestedKeywords: [],
  showSuggestions: false,
  loading: false,
  suggestedColours: [],
  suggestedCategory: null,
  uploadToken: null,
};

export type AnalysisAction =
  | { type: 'MODE_CHANGED'; value: SearchMode }
  | { type: 'HYDRATE_MODE'; mode: SearchMode; keyword: string }
  | { type: 'KEYWORD_CHANGED'; value: string }
  | { type: 'KEYWORD_SELECTED'; value: string }
  | { type: 'UPLOAD_START' }
  | { type: 'UPLOAD_SUCCESS'; uploadToken: string; analysis: AnalysisPayload }
  | { type: 'UPLOAD_FAILURE' };

export function analysisReducer(state: AnalysisState, action: AnalysisAction): AnalysisState {
  switch (action.type) {
    case 'MODE_CHANGED':
      // Search type is inferred at search time (a chosen photo => image, otherwise
      // keyword); this just records the inferred mode. The upload id is kept.
      if (action.value === state.mode) return state;
      return { ...state, mode: action.value };

    case 'HYDRATE_MODE':
      return { ...state, mode: action.mode, confirmedKeyword: action.keyword };

    case 'KEYWORD_CHANGED':
    case 'KEYWORD_SELECTED':
      return { ...state, confirmedKeyword: action.value };

    // Hide stale suggestions immediately; a new upload needs a fresh false → true edge
    // to reopen a panel the user had closed.
    case 'UPLOAD_START':
      return { ...state, showSuggestions: false, loading: true };

    case 'UPLOAD_SUCCESS': {
      const { analysis } = action;
      return {
        ...state,
        loading: false,
        uploadToken: action.uploadToken,
        confirmedKeyword: analysis.archetype,
        // The archetype is also the first classified tag; duplicates would render twice.
        suggestedKeywords: [...new Set(analysis.classified_tags ?? [])],
        showSuggestions: true,
        suggestedColours: [
          ...new Set(
            [analysis.colour_archetype, ...(analysis.colour_classified_tags ?? [])].filter(
              (colour): colour is string => Boolean(colour),
            ),
          ),
        ],
        suggestedCategory: analysis.category_archetype ?? null,
      };
    }

    case 'UPLOAD_FAILURE':
      return { ...state, loading: false };

    default:
      return state;
  }
}
