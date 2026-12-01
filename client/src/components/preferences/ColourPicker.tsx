import React from 'react';
import { COLORS } from '../../static/constants';

type Props = { selectedColors: string[]; toggleColour: (c: string) => void };

const CLEAR_SWATCH = 'Clear';

const ColourPicker: React.FC<Props> = ({ selectedColors, toggleColour }) => (
  <div className="color-swatch-grid">
    {COLORS.map((color) => {
      // "Clear" means "no colour filter": it is selected when nothing else is, and
      // picking it clears the rest. It never becomes a real colour id.
      const isClear = color.name === CLEAR_SWATCH;
      const isSelected = isClear ? selectedColors.length === 0 : selectedColors.includes(color.name);
      return (
        <button
          key={color.name}
          type="button"
          className={`swatch ${color.class}${isSelected ? ' selected' : ''}`}
          title={color.name}
          aria-label={color.name}
          aria-pressed={isSelected}
          onClick={() => (isClear ? toggleColour('None') : toggleColour(color.name))}
        />
      );
    })}
  </div>
);

export default ColourPicker;
