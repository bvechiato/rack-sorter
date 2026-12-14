import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import App from '../src/App';
import { StateProvider, useStore } from '../src/state/store';
import type { AppAction, AppState } from '../src/state/store';

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

type Api = { state: AppState; dispatch: (action: AppAction) => void };

function Probe({ onReady }: { onReady: (api: Api) => void }) {
  const { state, dispatch } = useStore();
  onReady({ state, dispatch });
  return null;
}

describe('App staged wizard (no mode tabs)', () => {
  let container: HTMLDivElement;
  let root: Root;
  let api: Api;

  beforeEach(() => {
    localStorage.clear();
    container = document.createElement('div');
    document.body.appendChild(container);
    root = createRoot(container);
    act(() => {
      root.render(
        <StateProvider>
          <App />
          <Probe onReady={value => { api = value; }} />
        </StateProvider>,
      );
    });
  });

  afterEach(() => {
    const activeRoot = root;
    act(() => activeRoot.unmount());
    container.remove();
  });

  it('has no mode tabs; starts on setup; renders no results yet', () => {
    expect(container.querySelectorAll('[role="tab"]').length).toBe(0);
    expect(container.querySelector('.setup-screen')).not.toBeNull();
    expect(container.querySelector('.apply-filters')).not.toBeNull();
  });

  it('moves to results on scrape, to setup on Edit, and back without re-searching', () => {
    act(() => api.dispatch({ type: 'SCRAPE_SUCCESS', pool: [], sessionToken: 'rs_session_5', uploadToken: null }));
    expect(api.state.ui.screen).toBe('empty');
    const edit = container.querySelector('.results-edit') as HTMLButtonElement | null;
    if (edit) act(() => edit.click());
    expect(api.state.ui.screen).toBe('setup');
    const back = container.querySelector('.setup-back') as HTMLButtonElement | null;
    expect(back).not.toBeNull();
    if (back) act(() => back.click());
    expect(api.state.ui.screen).toBe('empty');
    expect(api.state.search.sessionToken).toBe('rs_session_5');
  });
});
