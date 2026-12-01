export type Screen = 'setup' | 'loading' | 'results' | 'empty';

export interface UIState {
  /** Staged wizard screen; filters are always open on setup. */
  screen: Screen;
  traitSheetUrl: string | null;
  errorMessage: string | null;
}

export const initialUIState: UIState = {
  screen: 'setup',
  traitSheetUrl: null,
  errorMessage: null,
};

export type UIAction =
  | { type: 'SET_SCREEN'; screen: Screen }
  | { type: 'EDIT_SEARCH' }
  | { type: 'OPEN_TRAIT_SHEET'; itemUrl: string }
  | { type: 'CLOSE_TRAIT_SHEET' }
  | { type: 'SHOW_ERROR'; message: string }
  | { type: 'CLEAR_ERROR' };

export function uiReducer(state: UIState, action: UIAction): UIState {
  switch (action.type) {
    case 'SET_SCREEN':
      return { ...state, screen: action.screen };
    case 'EDIT_SEARCH':
      return { ...state, screen: 'setup', traitSheetUrl: null };
    case 'OPEN_TRAIT_SHEET':
      return { ...state, traitSheetUrl: action.itemUrl };
    case 'CLOSE_TRAIT_SHEET':
      return { ...state, traitSheetUrl: null };
    case 'SHOW_ERROR':
      return { ...state, errorMessage: action.message };
    case 'CLEAR_ERROR':
      return { ...state, errorMessage: null };
    default:
      return state;
  }
}
