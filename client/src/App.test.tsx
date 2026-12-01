import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import App from './App';
import { StateProvider, useStore } from './state/store';
import type { AppAction, AppState } from './state/store';

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

type Api = { state: AppState; dispatch: (action: AppAction) => void };

function Probe({ onReady }: { onReady: (api: Api) => void }) {
  const { state, dispatch } = useStore();
  onReady({ state, dispatch });
  return null;
}

describe('App mode tabs', () => {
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

  const tabs = () => Array.from(container.querySelectorAll('[role="tab"]')) as HTMLButtonElement[];

  it('locks both tabs during undo until a stamp from the active query settles it', () => {
    act(() => {
      api.dispatch({ type: 'SCRAPE_SUCCESS', pool: [], queryId: 5, uploadId: null });
      api.dispatch({ type: 'UNDO_START', queryId: 5 });
    });
    expect(tabs().every(tab => tab.disabled)).toBe(true);

    // A late response from another session must not unlock these tabs.
    act(() => api.dispatch({ type: 'UNDO_SUCCESS', pool: [], queryId: 99 }));
    expect(tabs().every(tab => tab.disabled)).toBe(true);

    act(() => api.dispatch({ type: 'UNDO_SUCCESS', pool: [], queryId: 5 }));
    expect(tabs().every(tab => tab.disabled)).toBe(false);
  });

  it('locks both tabs during a profile load and unlocks them on the matching response', () => {
    act(() => {
      api.dispatch({ type: 'SCRAPE_SUCCESS', pool: [], queryId: 5, uploadId: null });
      api.dispatch({ type: 'PROFILE_LOAD_START' });
    });
    expect(tabs().every(tab => tab.disabled)).toBe(true);

    act(() => api.dispatch({
      type: 'PROFILE_LOAD_SUCCESS', profile: { axes: [] } as any, queryId: 99,
    }));
    expect(tabs().every(tab => tab.disabled)).toBe(true);

    act(() => api.dispatch({
      type: 'PROFILE_LOAD_SUCCESS', profile: { axes: [] } as any, queryId: 5,
    }));
    expect(tabs().every(tab => tab.disabled)).toBe(false);
  });

  it('switches the selected tab when the idle user picks the other mode', () => {
    const [image, keyword] = tabs();
    expect(image.getAttribute('aria-selected')).toBe('true');

    act(() => keyword.click());
    expect(api.state.analysis.mode).toBe('keyword');
    expect(tabs()[1].getAttribute('aria-selected')).toBe('true');
  });
});
