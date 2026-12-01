import React, { useState } from 'react';

interface StyleStripProps {
  active: string[];
  disabled?: boolean;
  busy?: boolean;
  onToggle: (phrase: string) => void;
}

/** Global plain-language steering: no "feedback" vocabulary, no chip-panel framing. */
const PRESETS = ['less formal', 'more colour', 'dressier'];

const StyleStrip: React.FC<StyleStripProps> = ({ active, disabled = false, busy = false, onToggle }) => {
  const [draft, setDraft] = useState('');
  const locked = disabled || busy;
  const isActive = (phrase: string) => active.some(a => a.toLowerCase() === phrase.toLowerCase());

  const addDraft = () => {
    const phrase = draft.trim();
    if (!phrase || isActive(phrase)) return;
    onToggle(phrase);
    setDraft('');
  };

  return (
    <section className={`style-strip style-line${disabled ? ' is-disabled' : ''}`} aria-label="Show me items with">
      <form
        className="style-line-form"
        onSubmit={(event) => { event.preventDefault(); addDraft(); }}
      >
        <input
          className="style-input"
          type="text"
          autoComplete="off"
          placeholder="What are you after? e.g. less formal, more colour"
          value={draft}
          disabled={locked}
          onChange={(event) => setDraft(event.target.value)}
        />
      </form>

      <div className="style-chips">
        {PRESETS.filter(p => !isActive(p)).map(phrase => (
          <button key={phrase} type="button" className="style-chip" aria-pressed="false" disabled={locked} onClick={() => onToggle(phrase)}>
            {phrase}
          </button>
        ))}
      </div>

      {active.length > 0 && (
        <div className="style-tokens" aria-label="Active adjustments">
          {active.map(phrase => (
            <button key={phrase} type="button" className="style-chip on" aria-pressed="true" aria-label={`Remove ${phrase}`} disabled={locked} onClick={() => onToggle(phrase)}>
              {phrase} <span aria-hidden="true">✕</span>
            </button>
          ))}
        </div>
      )}
    </section>
  );
};

export default StyleStrip;
