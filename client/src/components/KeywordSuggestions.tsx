import React from 'react';

type Props = {
  keywords: string[];
  confirmedKeyword: string;
  onSelectKeyword: (k: string) => void;
};

const KeywordSuggestions: React.FC<Props> = ({ keywords, confirmedKeyword, onSelectKeyword }) => {
  return (
    <div className="keyword-suggestions" style={{ marginBottom: '16px' }}>
      <label>Keyword if image search fails</label>
      <div className="condition-chips">
        {keywords.map((keyword) => {
          const selected = confirmedKeyword === keyword;
          return (
            <button
              type="button"
              key={keyword}
              className={`chip keyword-chip ${selected ? 'selected' : ''}`}
              aria-pressed={selected}
              onClick={() => onSelectKeyword(keyword)}
            >
              {keyword}
            </button>
          );
        })}
      </div>
    </div>
  );
}

export default KeywordSuggestions;
