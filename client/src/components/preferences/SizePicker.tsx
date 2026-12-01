import React from 'react';
import { SIZES } from '../../static/constants';

type Props = { selectedSizes: string[]; toggleSize: (v: string) => void };

const SizePicker: React.FC<Props> = ({ selectedSizes, toggleSize }) => (
  <div className="size-picker-chips">
    {SIZES.map(size => {
      const isSelected = selectedSizes.includes(size.value);
      return (
        <button
          key={size.value}
          type="button"
          className={isSelected ? 'chip on' : 'chip'}
          aria-pressed={isSelected}
          onClick={() => toggleSize(size.value)}
        >
          {size.label.split(' / ')[0]}
        </button>
      );
    })}
  </div>
);

export default SizePicker;
