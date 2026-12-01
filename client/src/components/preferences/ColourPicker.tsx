import React from 'react';
import { COLORS } from '../../static/constants';

type Props = { selectedColors: string[]; toggleColour: (c: string) => void };

const ColourPicker: React.FC<Props> = ({ selectedColors, toggleColour }) => (
  <div className="color-swatch-grid">
    {COLORS.map((color) => {
      const isSelected = selectedColors.includes(color.name);
      return (
        <button
          key={color.name}
          type="button"
          className={`swatch ${color.class}${isSelected ? ' selected' : ''}`}
          title={color.name}
          aria-label={color.name}
          aria-pressed={isSelected}
          onClick={() => toggleColour(color.name)}
        />
      );
    })}
  </div>
);

export default ColourPicker;
