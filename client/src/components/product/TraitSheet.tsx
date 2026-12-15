import React, { useEffect, useReducer, useRef, useState } from 'react';
import { components } from '../../types/api';
import { TRAITS, Trait } from '../../static/constants';
import type { Direction, TraitPicks } from '../../state/types';
import TraitRadar from './TraitRadar';
import { useFocusTrap } from '../../useFocusTrap';

type ItemResponse = components['schemas']['ItemResponse'];
type TraitProfile = components['schemas']['TraitProfileResponse'];

interface TraitSheetProps {
  item: ItemResponse;
  /** Fired by Done with every queued trait; one request, one rerank. */
  onApply: (picks: TraitPicks) => Promise<void>;
  /** More/Less like this listing; applies immediately and closes the sheet. */
  onFeedback?: (direction: Direction) => Promise<void>;
  /** Exclude this listing's brand; applies immediately and closes the sheet. */
  onExcludeBrand?: (brand: string) => Promise<void>;
  /** Traits already applied to this item, so reopening the sheet reflects them. */
  appliedPicks?: TraitPicks;
  /** Debug view of the scorer's current axis positions. */
  profile?: TraitProfile | null;
  profileError?: string | null;
  onClose: () => void;
}

/** Queued picks are local until Done; applying and failure are explicit stages. */
type EditState =
  | { kind: 'editing'; picks: TraitPicks }
  | { kind: 'applying'; picks: TraitPicks }
  | { kind: 'error'; picks: TraitPicks; message: string };

type EditAction =
  | { type: 'PICK'; trait: Trait; direction: Direction }
  | { type: 'APPLY_START' }
  | { type: 'APPLY_ERROR'; message: string };

function editReducer(state: EditState, action: EditAction): EditState {
  switch (action.type) {
    case 'PICK':
      if (state.kind === 'applying' || state.picks[action.trait] === action.direction) {
        return state;
      }
      return {
        kind: 'editing',
        picks: { ...state.picks, [action.trait]: action.direction },
      };
    case 'APPLY_START':
      return { kind: 'applying', picks: state.picks };
    case 'APPLY_ERROR':
      return { kind: 'error', picks: state.picks, message: action.message };
    default:
      return state;
  }
}

const TraitSheet: React.FC<TraitSheetProps> = ({
  item,
  onApply,
  onFeedback,
  onExcludeBrand,
  appliedPicks,
  profile,
  profileError,
  onClose,
}) => {
  const [edit, dispatchEdit] = useReducer(editReducer, {
    kind: 'editing' as const,
    picks: appliedPicks ?? {},
  });
  const [showAxes, setShowAxes] = useState(false);
  const sheetRef = useRef<HTMLElement>(null);
  useFocusTrap(sheetRef);
  const picks = edit.picks;
  const applying = edit.kind === 'applying';
  const error = edit.kind === 'error' ? edit.message : null;

  useEffect(() => {
    const returnFocusTo = document.activeElement as HTMLElement | null;

    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    sheetRef.current?.focus();

    return () => {
      document.removeEventListener('keydown', onKey);
      // Return focus to the Tune trigger so keyboard users do not lose their place.
      if (returnFocusTo && document.contains(returnFocusTo)) returnFocusTo.focus();
    };
  }, [onClose]);

  const pick = (trait: Trait, direction: Direction) => {
    dispatchEdit({ type: 'PICK', trait, direction });
  };

  const rate = async (direction: Direction) => {
    if (applying) return;
    try {
      await onFeedback?.(direction);
      onClose();
    } catch {
      // App surfaces the error toast; keep sheet open on failure.
    }
  };

  const apply = async () => {
    if (applying) return;

    const active = Object.entries(picks) as [Trait, Direction][];
    if (active.length === 0) {
      onClose();
      return;
    }

    dispatchEdit({ type: 'APPLY_START' });
    try {
      await onApply(picks);
      onClose();
    } catch (err) {
      // Keep the sheet open so the user can retry; the local picks are unchanged.
      dispatchEdit({
        type: 'APPLY_ERROR',
        message: (err instanceof Error && err.message) || 'Could not apply those adjustments.',
      });
    }
  };

  const excludeBrand = async (brand: string) => {
    if (applying) return;
    try {
      await onExcludeBrand?.(brand);
      onClose();
    } catch {
      // App surfaces the error toast; keep sheet open on failure.
    }
  };

  const canExcludeBrand = Boolean(
    onExcludeBrand && item.brand && item.brand.trim().toLowerCase() !== 'unbranded',
  );

  const active = Object.entries(picks) as [Trait, Direction][];
  const pickCount = active.length;

  return (
    <div className="trait-sheet-root">
      <div className="trait-sheet-scrim" onClick={onClose} aria-hidden="true" />

      <section
        className="trait-sheet"
        role="dialog"
        aria-modal="true"
        aria-labelledby="trait-sheet-title"
        tabIndex={-1}
        ref={sheetRef}
      >
        <div className="trait-sheet-grabber" aria-hidden="true" />

        <div className="trait-sheet-scroll">
          <header className="trait-sheet-head">
            <img className="trait-sheet-thumb" src={item.image_url} alt="" />
            <div className="trait-sheet-heading">
              {item.brand && <div className="trait-sheet-brand">{item.brand}</div>}
              <div className="trait-sheet-title" id="trait-sheet-title">{item.title}</div>
              <a className="trait-sheet-vinted" href={item.url} target="_blank" rel="noopener noreferrer">View on Vinted ↗</a>
            </div>
            <button type="button" className="trait-sheet-close" onClick={onClose} aria-label="Close">✕</button>
          </header>

          <section className="trait-sheet-section react-section">
            <h3 className="trait-sheet-section-title">React to this listing</h3>
            <div className="trait-react-grid">
              <button type="button" className="trait-react-btn more" disabled={applying} onClick={() => rate('MORE')}><b>More like this</b></button>
              <button type="button" className="trait-react-btn less" disabled={applying} onClick={() => rate('LESS')}><b>Less like this</b></button>
            </div>
            {canExcludeBrand && item.brand && (
              <button
                type="button"
                className="trait-exclude-brand-btn"
                disabled={applying}
                onClick={() => excludeBrand(item.brand!)}
              >
                <span aria-hidden="true">⊘</span> Exclude all {item.brand}
              </button>
            )}
          </section>

          <section className="trait-sheet-section">
            <h3 className="trait-sheet-section-title">Show me items with…</h3>
            <p className="trait-sheet-caption">Applies when you tap Done.</p>

            <div className="trait-table" role="table" aria-label="Adjust traits">
              <div className="trait-row trait-header" role="row">
                <div role="columnheader" />
                <div className="trait-th" role="columnheader">Less similar</div>
                <div className="trait-th" role="columnheader">More similar</div>
              </div>
              {TRAITS.map(trait => (
                <div className="trait-row" role="row" key={trait.key}>
                  <div className="trait-row-label" role="cell">
                    {trait.label}
                    {trait.beta && <span className="trait-row-tag">beta</span>}
                  </div>
                  <div role="cell">
                    <button
                      type="button"
                      className={`trait-cell ${picks[trait.key] === 'LESS' ? 'active' : ''}`}
                      aria-pressed={picks[trait.key] === 'LESS'}
                      aria-label={`Less similar ${trait.label.toLowerCase()}`}
                      disabled={applying}
                      onClick={() => pick(trait.key, 'LESS')}
                    />
                  </div>
                  <div role="cell">
                    <button
                      type="button"
                      className={`trait-cell ${picks[trait.key] === 'MORE' ? 'active' : ''}`}
                      aria-pressed={picks[trait.key] === 'MORE'}
                      aria-label={`More similar ${trait.label.toLowerCase()}`}
                      disabled={applying}
                      onClick={() => pick(trait.key, 'MORE')}
                    />
                  </div>
                </div>
              ))}
            </div>
          </section>

          <button
            type="button"
            className="trait-axes-toggle"
            aria-expanded={showAxes}
            onClick={() => setShowAxes(value => !value)}
          >
            <span aria-hidden="true">{showAxes ? '▾' : '▸'}</span> Trait axes <span className="trait-axes-debug">debug</span>
          </button>

          {showAxes && (
            profileError ? (
              <p className="trait-axes-error" role="status">Axes unavailable: {profileError}</p>
            ) : profile ? (
              <TraitRadar profile={profile} />
            ) : (
              <p className="trait-axes-empty" role="status">Axes appear once results are ranked.</p>
            )
          )}
        </div>

        <footer className="trait-sheet-foot">
          <div className="trait-sheet-status" role="status" aria-live="polite">
            {error ? (
              <span className="trait-sheet-error">{error}</span>
            ) : applying ? (
              'Updating results…'
            ) : (
              <span>{pickCount ? `${pickCount} pick${pickCount > 1 ? 's' : ''}` : 'No adjustments selected'}</span>
            )}
          </div>
          <button type="button" className="trait-sheet-done" onClick={apply} disabled={applying}>
            {applying ? 'Applying…' : pickCount ? `Done · ${pickCount} pick${pickCount > 1 ? 's' : ''}` : 'Done'}
          </button>
        </footer>
      </section>
    </div>
  );
};

export default TraitSheet;
