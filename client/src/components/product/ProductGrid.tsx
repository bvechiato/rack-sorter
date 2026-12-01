import React from 'react';
import Masonry from 'react-masonry-css';
import ProductCard from './ProductCard';
import { components } from '../../types/api';

type ItemResponse = components['schemas']['ItemResponse'];

interface ProductGridProps {
  products: ItemResponse[];
  onOpen: (itemUrl: string) => void;
  disabled?: boolean;
}

const ProductGrid: React.FC<ProductGridProps> = ({ products, onOpen, disabled }) => {
  if (!products || products.length === 0) return null;
  const breakpointColumnsObj = { default: 4, 1100: 3, 768: 2, 480: 2 };
  return (
    <div className="product-grid" style={{ width: '100%', padding: '0 8px', boxSizing: 'border-box' }}>
      <Masonry breakpointCols={breakpointColumnsObj} className="results-grid-masonry" columnClassName="results-grid-masonry_column">
        {products.map((item, index) => (
          <ProductCard key={item.url || index} item={item} onOpen={onOpen} disabled={disabled} />
        ))}
      </Masonry>
    </div>
  );
};

export default ProductGrid;
