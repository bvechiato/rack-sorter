import React, { useState } from 'react';
import { MAX_BRAND_LENGTH, MAX_EXCLUDED_BRANDS, normalizeBrandKey } from '../state/filters';

const BRAND_EXCLUDE_PRESETS = [
  'Shein',
  'Primark',
  'Boohoo',
  'PrettyLittleThing',
  'Temu',
] as const;

interface BrandExcludeBarProps {
  open: boolean;
  excludedBrands: string[];
  disabled?: boolean;
  onToggleBrand: (brand: string) => void;
  onClearAll: () => void;
}

const BrandExcludeBar: React.FC<BrandExcludeBarProps> = ({
  open,
  excludedBrands,
  disabled = false,
  onToggleBrand,
  onClearAll,
}) => {
  const [draft, setDraft] = useState('');
  const [formError, setFormError] = useState<string | null>(null);

  const isExcluded = (brand: string) => {
    const key = normalizeBrandKey(brand);
    return key.length > 0 && excludedBrands.some(existing => normalizeBrandKey(existing) === key);
  };

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    setFormError(null);
    const cleaned = draft.trim().slice(0, MAX_BRAND_LENGTH).trim();
    const key = normalizeBrandKey(cleaned);
    if (!key) return;
    if (isExcluded(cleaned)) {
      setFormError(`"${cleaned}" is already excluded.`);
      return;
    }
    if (excludedBrands.length >= MAX_EXCLUDED_BRANDS) {
      setFormError(`Maximum of ${MAX_EXCLUDED_BRANDS} excluded brands reached.`);
      return;
    }
    onToggleBrand(cleaned);
    setDraft('');
  };

  if (!open && excludedBrands.length === 0) return null;

  return (
    <div className="brand-exclude-wrap">
      {excludedBrands.length > 0 && (
        <div className="brand-exclude-active" aria-label="Excluded brands">
          <span className="brand-exclude-label">Excluded:</span>
          <div className="brand-exclude-chips">
            {excludedBrands.map(brand => (
              <button
                key={normalizeBrandKey(brand)}
                type="button"
                className="brand-chip excluded"
                disabled={disabled}
                aria-label={`Remove ${brand} exclusion`}
                onClick={() => onToggleBrand(brand)}
              >
                <span aria-hidden="true">⊘</span> {brand} <span aria-hidden="true">×</span>
              </button>
            ))}
            <button
              type="button"
              className="brand-exclude-clear"
              disabled={disabled}
              onClick={onClearAll}
            >
              Clear all
            </button>
          </div>
        </div>
      )}

      {open && (
        <section className="brand-exclude-panel" aria-label="Exclude brands">
          <div className="brand-exclude-head">
            <span className="brand-exclude-title">Exclude brands from results</span>
            <span className="brand-exclude-counter">
              {excludedBrands.length} / {MAX_EXCLUDED_BRANDS}
            </span>
          </div>

          <div className="brand-exclude-chips">
            {BRAND_EXCLUDE_PRESETS.map(preset => {
              const active = isExcluded(preset);
              return (
                <button
                  key={preset}
                  type="button"
                  className={active ? 'brand-chip excluded' : 'brand-chip'}
                  aria-pressed={active}
                  disabled={disabled || (!active && excludedBrands.length >= MAX_EXCLUDED_BRANDS)}
                  onClick={() => {
                    setFormError(null);
                    onToggleBrand(preset);
                  }}
                >
                  {active ? `⊘ ${preset}` : preset}
                </button>
              );
            })}
          </div>

          <form className="brand-exclude-form" onSubmit={handleSubmit}>
            <input
              type="text"
              className="brand-exclude-input"
              aria-label="Add brand to exclude"
              maxLength={MAX_BRAND_LENGTH}
              placeholder="Add brand…"
              value={draft}
              disabled={disabled}
              onChange={(e) => {
                setFormError(null);
                setDraft(e.target.value);
              }}
            />
            <button
              type="submit"
              className="brand-exclude-submit"
              disabled={disabled || !draft.trim()}
            >
              Exclude
            </button>
          </form>

          {formError && (
            <p className="brand-exclude-error" role="status">{formError}</p>
          )}
        </section>
      )}
    </div>
  );
};

export default BrandExcludeBar;
