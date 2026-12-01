import React from 'react';
import { CATEGORIES, CONDITION_OPTIONS } from '../../static/constants';
import SizePicker from './SizePicker';
import ColourPicker from './ColourPicker';

type Props = {
  selectedSizes: string[];
  toggleSize: (v: string) => void;
  maxPrice: string;
  setMaxPrice: (v: string) => void;
  selectedCategory: string;
  setSelectedCategory: (v: string) => void;
  selectedColors: string[];
  toggleColour: (v: string) => void;
  selectedConditions: string[];
  toggleCondition: (v: string) => void;
  onScrape: () => void;
  onClearFilters: () => void;
};

/** Staged-wizard setup screen: filters are always visible; one apply button. */
const PreferencesPanel: React.FC<Props> = ({
  selectedSizes,
  toggleSize,
  maxPrice,
  setMaxPrice,
  selectedCategory,
  setSelectedCategory,
  selectedColors,
  toggleColour,
  selectedConditions,
  toggleCondition,
  onScrape,
  onClearFilters,
}) => {
  return (
    <section className="preferences-panel" aria-label="Search filters">
      <div className="preferences-panel-head">
        <span className="preferences-panel-title">Filters (optional) · sent to Vinted</span>
      </div>

      <div className="preferences-grid">
        <label className="preferences-field">
          <span>Category</span>
          <select value={selectedCategory} onChange={(e) => setSelectedCategory(e.target.value)}>
            {CATEGORIES.map(cat => <option key={cat} value={cat}>{cat}</option>)}
          </select>
        </label>
        <label className="preferences-field">
          <span>Max price</span>
          <input type="number" min="0" value={maxPrice} onChange={(e) => setMaxPrice(e.target.value)} placeholder="Any" />
        </label>
      </div>

      <div className="preferences-group">
        <div className="preferences-group-head"><span>Sizes</span></div>
        <SizePicker selectedSizes={selectedSizes} toggleSize={toggleSize} />
      </div>

      <div className="preferences-group">
        <div className="preferences-group-head"><span>Colours</span></div>
        <ColourPicker selectedColors={selectedColors} toggleColour={toggleColour} />
      </div>

      <div className="preferences-group">
        <div className="preferences-group-head"><span>Condition</span></div>
        <div className="preferences-conditions">
          {CONDITION_OPTIONS.map(option => {
            const isSelected = selectedConditions.includes(option.value);
            return (
              <button
                key={option.value}
                type="button"
                className={isSelected ? 'condition-chip on' : 'condition-chip'}
                aria-pressed={isSelected}
                onClick={() => toggleCondition(option.value)}
              >
                {option.label}
              </button>
            );
          })}
        </div>
      </div>

      <button type="button" className="preferences-clear" onClick={onClearFilters}>Clear all</button>
      <button type="button" className="apply-filters" onClick={onScrape}>Search Vinted</button>
    </section>
  );
};

export default PreferencesPanel;
