import type { components } from '../../src/types/api';

/**
 * Deterministic canned data for the mocked app API (Step 3).
 * Shapes match the generated contract in `client/src/types/api.d.ts`.
 */
type ItemResponse = components['schemas']['ItemResponse'];
type AnalyseAnchorImageResponse = components['schemas']['AnalyseAnchorImageResponse'];
type SessionResponse = components['schemas']['SessionResponse'];
type TraitProfileResponse = components['schemas']['TraitProfileResponse'];

/** Self-contained image; no external network. (Real `FileReader` test image is Step 4.) */
const PIXEL_DATA_URI =
  'data:image/svg+xml;utf8,' +
  encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"><rect width="1" height="1" fill="#000"/></svg>');

export const UPLOAD_TOKEN = 'rs_upload_101';
export const SESSION_TOKEN = 'rs_session_9001';

/** Canned `POST /analyze` analysis. */
const CANNED_ANALYSIS: AnalyseAnchorImageResponse['analysis'] = {
  archetype: 'striped tee',
  classified_tags: ['striped tee', 'striped', 'tee', 'short sleeve', 'cotton'],
  colour_archetype: 'Blue',
  colour_classified_tags: ['Grey', 'White'],
  category_archetype: 'Tops & t-shirts',
};

export const CANNED_ANALYZE_RESPONSE: AnalyseAnchorImageResponse = {
  token: UPLOAD_TOKEN,
  analysis: CANNED_ANALYSIS,
};

function item(n: number, title: string, score: number, brand: string): ItemResponse {
  return {
    title,
    brand,
    url: `https://www.vinted.fr/items/${1000 + n}`,
    image_url: PIXEL_DATA_URI,
    similarity_score: score,
    rerank_score: null,
  };
}

/** Canned listing pool (≥3 deterministic real-shaped items; unique `url`). */
export const CANNED_POOL: ItemResponse[] = [
  item(1, 'Striped cotton tee, blue, M', 0.98, 'Shein'),
  item(2, 'Navy striped shirt, S', 0.91, 'AllSaints'),
  item(3, 'Light striped blouse, L', 0.87, 'Zara'),
  item(4, 'White striped tee, XS', 0.82, 'Primark'),
];

/** Deterministic rerank output: same items, reversed order. */
const CANNED_RERANKED_POOL: ItemResponse[] = [...CANNED_POOL].reverse();

export function cannedPoolResponse(sessionToken: string = SESSION_TOKEN): SessionResponse {
  return { pool: CANNED_POOL, token: sessionToken };
}

export function cannedRerankResponse(sessionToken: string = SESSION_TOKEN): SessionResponse {
  return { pool: CANNED_RERANKED_POOL, token: sessionToken };
}

const TRAIT_KEYS = ['sleeves', 'neckline', 'length', 'pattern', 'fit'] as const;

function zeros(): Record<string, number> {
  return Object.fromEntries(TRAIT_KEYS.map(k => [k, 0]));
}

/** Canned `GET /trait-profile`. */
export const CANNED_TRAIT_PROFILE: TraitProfileResponse = {
  count: CANNED_POOL.length,
  mean: zeros(),
  std: { ...zeros(), sleeves: 1, neckline: 1, length: 1, pattern: 1, fit: 1 },
  anchor: zeros(),
  item: null,
};
