import { describe, expect, it } from 'vitest';
import { initialUIState, uiReducer } from '../../src/state/ui';
import type { UIAction, UIState } from '../../src/state/ui';

function run(state: UIState, ...actions: UIAction[]): UIState {
  return actions.reduce(uiReducer, state);
}

describe('uiReducer', () => {
  it('keeps screen, sheet and error state as independent transitions', () => {
    const state = run(
      initialUIState,
      { type: 'OPEN_TRAIT_SHEET', itemUrl: 'u1' },
      { type: 'SHOW_ERROR', message: 'backend down' },
      { type: 'CLOSE_TRAIT_SHEET' },
      { type: 'CLEAR_ERROR' },
    );

    expect(state).toEqual({
      screen: 'setup',
      traitSheetUrl: null,
      errorMessage: null,
    });
  });
});
