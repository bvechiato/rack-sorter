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
        {keywords.map((keyword) => (
          <div
            key={keyword}
            className={`chip keyword-chip ${confirmedKeyword === keyword ? 'selected' : ''}`}
            onClick={() => onSelectKeyword(keyword)}
          >
            {keyword}
          </div>
        ))}
      </div>
    </div>
  );
}

export default KeywordSuggestions;
