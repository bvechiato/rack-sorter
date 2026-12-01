import React from 'react';
import type { SearchMode } from '../state/mode';

type Props = {
  mode: SearchMode;
  onChange: (mode: SearchMode) => void;
  disabled?: boolean;
};

const MODE_COPY: Record<SearchMode, { label: string; caption: string }> = {
  image: {
    label: '📷 Image',
    caption: 'Find listings that look like your photo.',
  },
  keyword: {
    label: '⌨️ Keyword',
    caption: 'Find listings by what you call it.',
  },
};

const ModeTabs: React.FC<Props> = ({ mode, onChange, disabled }) => (
  <div className="mode-tabs">
    <div className="mode-tabs-buttons" role="tablist" aria-label="Search mode">
      {(['image', 'keyword'] as SearchMode[]).map(value => (
        <button
          key={value}
          type="button"
          role="tab"
          aria-selected={mode === value}
          className={mode === value ? 'mode-tab on' : 'mode-tab'}
          disabled={disabled}
          onClick={() => onChange(value)}
        >
          {MODE_COPY[value].label}
        </button>
      ))}
    </div>
    <p className="mode-caption">{MODE_COPY[mode].caption}</p>
  </div>
);

export default ModeTabs;
