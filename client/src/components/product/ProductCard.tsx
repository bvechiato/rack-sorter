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
  <button
    type="button"
    className="product-card browse-card"
    disabled={disabled}
    onClick={() => onOpen(item.url)}
  >
    <img src={item.image_url} alt={item.title || 'Listing'} loading="lazy" className="product-img" />
    <span className="product-info">
      {item.brand && <span className="product-brand">{item.brand}</span>}
      <span className="product-title">{item.title}</span>
    </span>
  </button>
);

export default ProductCard;
