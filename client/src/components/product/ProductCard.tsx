import React from 'react';
import { components } from '../../types/api';
import '../../styles/product.css';

type ItemResponse = components['schemas']['ItemResponse'];

interface ProductCardProps {
  item: ItemResponse;
  /** Browse-only grid: tapping a card opens the item sheet; no percentage badge. */
  onOpen: (itemUrl: string) => void;
  disabled?: boolean;
}

const ProductCard: React.FC<ProductCardProps> = ({ item, onOpen, disabled }) => (
  <div
    className="product-card browse-card"
    role="button"
    tabIndex={disabled ? -1 : 0}
    aria-disabled={disabled || undefined}
    onClick={() => !disabled && onOpen(item.url)}
    onKeyDown={(event) => {
      if (disabled) return;
      if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onOpen(item.url); }
    }}
  >
    <img src={item.image_url} alt={item.title || 'Listing'} loading="lazy" className="product-img" />
    <div className="product-info">
      <div className="product-title">{item.title}</div>
    </div>
  </div>
);

export default ProductCard;
