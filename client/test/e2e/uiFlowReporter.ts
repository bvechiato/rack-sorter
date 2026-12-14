import fs from 'node:fs';
import path from 'node:path';
import type { FullResult, Reporter, TestCase, TestResult, TestStep } from '@playwright/test/reporter';
import { safeSlug, testSlug, type RecordedApiCall, type StoryboardFrame, type UiFlowMeta } from './uiFlowRecorder';

const SUITE_TITLES: Record<string, string> = {
  smoke: 'Smoke',
  setup: 'Setup & filters',
  upload: 'Image upload',
  'upload-lightbox': 'Upload lightbox',
  keyword: 'Keyword search',
  search: 'Initial search & edit',
  'rating-undo': 'Rating & undo',
  'trait-sheet': 'Trait sheet',
  'style-strip': 'Style strip',
  persistence: 'Persistence',
  'session-tokens': 'Session tokens',
  async: 'Async & races',
  error: 'Error handling',
  'keyboard-a11y': 'Keyboard & a11y',
  mobile: 'Mobile viewport',
};

interface UiFlowEvent {
  src: string;
  dst: string;
  label: string;
  dashed: boolean;
  details?: string[];
}

interface CollectedUiFlow {
  id: string;
  suite: string;
  suiteTitle: string;
  name: string;
  title: string;
  category: string;
  nodeid: string;
  frames: StoryboardFrame[];
  steps: string[];
  events: UiFlowEvent[];
  participants: string[];
  eventCount: number;
  mermaid: string;
}

function sanitizeMermaid(text: string): string {
  return text.replace(/\s+/g, ' ').replace(/;/g, ',').replace(/#/g, 'num ').trim();
}

function humanizeSuite(stem: string): string {
  if (SUITE_TITLES[stem]) return SUITE_TITLES[stem];
  const words = stem.replace(/[-_]+/g, ' ').trim();
  return words ? words[0].toUpperCase() + words.slice(1) : stem;
}

const FRIENDLY_TITLES: Record<string, string> = {
  // Keyword & setup
  'keyword hidden once image set + keyword present; keyword still sent': 'Hide keyword input once photo is analyzed (still sent for fallback)',
  'keyword-only keeps field; keyword field visible': 'Show keyword input when searching without a photo',
  'suggestions: "Keyword if image search fails"; chips selectable; stay visible; duplicates removed': 'Select fallback keyword suggestion chips without duplicates',
  'Clear all resets filters': 'Clear all resets selected marketplace filters',
  'filters always visible; filter body sent; Clear all resets': 'Configure marketplace filters on setup screen',
  'invalid price cap blocked; missing keyword blocked; no request': 'Block search when price cap is invalid or keyword is missing',
  'no photo -> keyword-only search; keyword typing; keyword-only keeps field': 'Start a keyword-only search without a photo',
  'app boots on setup; headline; upload; keyword; filters; one Search Vinted; no mode tabs; no backend': 'Initial setup screen with upload, keyword, and filters',
  // Upload & lightbox
  'committed image picked via real input; real FileReader; original preserved': 'Upload a reference photo via file picker',
  'drag & drop an image onto the tile (real DataTransfer)': 'Upload a reference photo via drag & drop',
  're-picking the same file fires analysis again': 'Re-selecting the same reference photo re-runs analysis',
  're-picking is disabled while analyzing': 'Disable replacing reference photo while analysis is running',
  'rejects a non-image file: no /analyze, no preview, error surfaced': 'Reject non-image upload with an error message',
  'rejects an empty image file': 'Reject empty image file upload',
  'rejects an image over the 10 MB limit': 'Reject reference photo larger than 10 MB',
  'Replace opens picker; drag & drop swaps image; view-only; no clear/remove': 'Replace reference photo via button or drag & drop',
  'upload: analyzing -> suggested keywords + seeded category/colours; keyword auto-filled': 'Photo analysis suggests keywords and seeds category & colours',
  'failed analysis keeps preview + shows error': 'Keep uploaded photo preview and show error if analysis fails',
  'lightbox: View opens; dialog; close focused; Esc + backdrop; focus restored; original; no re-trigger': 'Open reference photo in full-size lightbox and close cleanly',
  // Search
  'Edit keeps results; Back to results without re-searching; new search resets + fresh query_id': 'Edit search filters or return to previous results',
  'empty state; Edit search; Clear filters': 'Empty results screen offers Edit search and Clear filters',
  'filters sent correctly': 'Selected marketplace filters are sent with search',
  'loading screen shown while scraping': 'Show loading state while searching Vinted',
  'results: N results for keyword; Edit; grid; open card': 'Browse results grid and open an item card',
  'keyword mode -> POST /search_keyword, no upload; image mode -> POST /fetch_initial + X-Session-Token': 'Route keyword searches and photo searches to their respective endpoints',
  'request failure -> setup + error toast': 'Return to setup screen with error toast when search fails',
  // Rating, undo, trait sheet, style strip
  'Less like this -> one rerank': 'Rate an item "Less like this" to rerank results',
  'More like this -> one rerank; sheet closes; order updates; busy': 'Rate an item "More like this" to rerank results',
  'background fetch_more on 2nd rating; 3rd rerank refreshes with new results': 'Prefetch more results in the background and surface them on the next rating',
  'failed background fetch_more never blocks or breaks a rating': 'Ignore background fetch-more errors without blocking or breaking ratings',
  'Undo: preview -> confirm/cancel -> undo request -> rerank no fetch -> one slot returned': 'Undo the last rating with confirmation preview',
  'feedback/last 404 safe; no undo when none': 'Disable Undo button when no ratings have been made yet',
  'applied picks restored on reopen': 'Previously applied trait picks stay selected when reopening item',
  'immediate More like this / Less like this closes sheet; one request': 'Quick More/Less rating from item sheet closes and reranks',
  'Trait axes debug; radar; axes unavailable without blocking': 'Inspect trait-axis debug radar inside item sheet',
  'trait table; Less/More similar per trait; queued until Done; one batched request': 'Adjust physical traits and apply them together on Done',
  'opens with GET /trait-profile; dialog; focus in + returned; close; Esc + scrim': 'Open item trait sheet dialog and restore focus on close',
  'presets; aesthetic not undoable; remove token untoggles': 'Apply suggested style presets and remove active style pills',
  'type phrase + Enter; immediate rerank; active token; not undoable': 'Type a custom style phrase to immediately rerank results',
  // Async & races
  'analyzing in-progress; single-flight; disabled; then settles': 'Show analyzing state and prevent duplicate actions until ready',
  'late upload does not overwrite keyword session / no race': 'Ignore late photo analysis if user already started keyword search',
  'loading screen while scraping; results when ready': 'Transition from loading screen to results grid once ready',
  'reranking busy; cards disabled; settles': 'Disable item cards while reranking until results settle',
  // Error handling
  'GET /feedback/last 404 safe; profile failure non-blocking': 'Handle missing undo history and trait-profile errors gracefully',
  'image search failure -> setup + toast': 'Return to setup with error toast if image search fails',
  'POST /analyze failure -> toast + preview kept; retry works': 'Show error toast if photo analysis fails and allow retry',
  'rating failure -> toast; REQUEST_FAILED; not a false success': 'Show error toast if rating fails without faking success',
  'search failure -> setup + toast; dismiss clears': 'Show dismissible error toast when search fails',
  'undo failure -> reopens confirmation': 'Reopen undo confirmation with error if undo request fails',
  // Persistence
  'keyword, sizes, price, conditions persisted + restored on reload': 'Restore keyword and marketplace filters after page reload',
  'localStorage cleared -> clean setup; seeded storage restores filters': 'Start clean when storage is empty and restore saved filters',
  'results, query_id, picks, undo NOT persisted; mode not persisted': 'Do not persist results, ratings, or search mode across reloads',
  // Session tokens & security
  '401 -> session expired toast; no fake success': 'Show session expired message on 401 unauthorized response',
  'every session-scoped request carries X-Session-Token': 'Send session token header on every search, rating, and undo request',
  'image mode: /analyze token flows into /fetch_initial X-Session-Token header; no numeric ids': 'Reuse photo analysis session token for image search without numeric IDs',
  'keyword mode: /search_keyword mints its own token; no upload id in body': 'Mint fresh session token for keyword search with no upload ID',
  'token is not echoed in URLs or query params': 'Keep session token out of browser URLs and query parameters',
  // Keyboard & accessibility
  'anchor lightbox keyboard: Enter opens; close focused; Esc closes; focus restored': 'Open and close reference photo lightbox using keyboard only',
  'error toast role=alert + Dismiss; aria-live status': 'Announce error toasts and status updates to screen readers',
  'focus trap: Tab stays inside lightbox; Shift+Tab wraps': 'Trap Tab and Shift+Tab keyboard focus inside photo lightbox',
  'keyboard search: type keyword, Tab to Search Vinted, Enter submits': 'Complete a keyword search using keyboard only',
  'keyword input has an explicit accessible name': 'Provide accessible label for keyword input field',
  'keyword suggestion chips are real buttons (keyboard + aria-pressed)': 'Navigate and toggle keyword suggestion chips via keyboard',
  'real buttons: conditions/sizes/colours aria-pressed; disabled semantics': 'Expose filter chips as accessible toggle buttons',
  'trait sheet keyboard: focus in; Esc closes; focus returned; aria-pressed + aria-expanded': 'Operate item trait sheet dialog using keyboard only',
  // Mobile
  'mobile upload + lightbox': 'Upload reference photo and open lightbox on mobile viewport',
  'small viewport; reference-row wraps; filters; upload; keyword': 'Wrap reference photo, suggestions, and filters cleanly on mobile',
  'touch search; results; open card sheet; rate; status reachable': 'Search, open item sheet, and rate items on mobile touch screen',
};

function humanizeFlowTitle(rawTitle: string): string {
  if (FRIENDLY_TITLES[rawTitle]) return FRIENDLY_TITLES[rawTitle];
  const cleaned = rawTitle
    .replace(/\s*->\s*/g, ' → ')
    .replace(/\s*\(real [^)]+\)/gi, '')
    .replace(/\s+/g, ' ')
    .trim();
  return cleaned ? cleaned[0].toUpperCase() + cleaned.slice(1) : rawTitle;
}

function classifyUiFlow(suite: string, title: string): string {
  const lower = `${suite} ${title}`.toLowerCase();
  if (suite === 'keyboard-a11y' || lower.includes('a11y') || lower.includes('keyboard') || lower.includes('focus')) {
    return 'a11y';
  }
  if (suite === 'mobile' || lower.includes('mobile') || lower.includes('viewport')) {
    return 'mobile';
  }
  if (suite === 'session-tokens' || lower.includes('x-session-token') || lower.includes('isolated')) {
    return 'security';
  }
  if (suite === 'persistence' || lower.includes('reload') || lower.includes('persist')) {
    return 'persistence';
  }
  if (suite === 'async' || lower.includes('race') || lower.includes('stale') || lower.includes('slow')) {
    return 'async';
  }
  if (
    lower.includes('404')
    || lower.includes('422')
    || lower.includes('reject')
    || lower.includes('disabled')
    || lower.includes('blocked')
    || lower.includes('invalid')
  ) {
    return 'validation';
  }
  if (
    suite === 'error'
    || lower.includes('failure')
    || lower.includes('failed analysis')
    || lower.includes('500')
    || lower.includes('502')
  ) {
    return 'error';
  }
  return 'main flow';
}

interface TimedStep {
  title: string;
  timestamp: number;
}

function extractSteps(steps: TestStep[]): TimedStep[] {
  const customSteps: TimedStep[] = [];
  const apiSteps: TimedStep[] = [];

  const walk = (list: TestStep[]) => {
    for (const step of list) {
      const ts = step.startTime instanceof Date ? step.startTime.getTime() : 0;
      if (step.category === 'test.step') {
        customSteps.push({ title: step.title, timestamp: ts });
      } else if (step.category === 'pw:api') {
        const t = step.title;
        if (
          t.startsWith('Navigate to')
          || t.startsWith('Click ')
          || t.startsWith('Fill ')
          || t.startsWith('Set input files')
          || t.startsWith('Press ')
          || t.startsWith('Reload')
          || t.startsWith('Select option')
        ) {
          apiSteps.push({ title: t, timestamp: ts });
        }
      }
      if (step.steps?.length) walk(step.steps);
    }
  };
  walk(steps);

  const chosen = customSteps.length > 0 ? customSteps : apiSteps;
  // Cap to keep diagrams readable.
  return chosen.slice(0, 14);
}

function buildUiDiagram(steps: TimedStep[], apiCalls: RecordedApiCall[]): {
  events: UiFlowEvent[];
  participants: string[];
  mermaid: string;
} {
  const timed: Array<{ ts: number; order: number; ev: UiFlowEvent }> = [];
  let seq = 0;
  for (const step of steps) {
    timed.push({
      ts: step.timestamp,
      order: seq++,
      ev: {
        src: 'User',
        dst: 'UI',
        label: sanitizeMermaid(step.title.length > 72 ? `${step.title.slice(0, 71)}…` : step.title),
        dashed: false,
      },
    });
  }
  for (const call of apiCalls) {
    timed.push({
      ts: call.timestamp || Number.MAX_SAFE_INTEGER,
      order: seq++,
      ev: {
        src: 'UI',
        dst: 'API',
        label: sanitizeMermaid(`${call.method} ${call.path}`),
        dashed: false,
        details: [call.detail],
      },
    });
  }
  timed.sort((a, b) => a.ts - b.ts || a.order - b.order);
  const events = timed.map(t => t.ev);

  const order = ['User', 'UI', 'API'];
  const seen = new Set<string>();
  for (const ev of events) {
    seen.add(ev.src);
    seen.add(ev.dst);
  }
  const participants = order.filter(p => seen.has(p));

  const lines = ['sequenceDiagram'];
  for (const p of participants) {
    lines.push(`    participant ${p}`);
  }
  for (const ev of events) {
    const arrow = ev.dashed ? '-->>' : '->>';
    lines.push(`    ${ev.src}${arrow}${ev.dst}: ${ev.label}`);
  }
  return { events, participants, mermaid: `${lines.join('\n')}\n` };
}

class UiFlowReporter implements Reporter {
  private readonly outDir: string;
  private readonly collected = new Map<string, CollectedUiFlow>();

  constructor() {
    this.outDir = process.env.RS_EMIT_UI_FLOWS || '';
  }

  onTestEnd(test: TestCase, result: TestResult): void {
    if (!this.outDir || result.status !== 'passed') return;

    const metaAttachment = result.attachments.find(a => a.name === 'ui-flow-meta' && a.body);
    let meta: UiFlowMeta = { frames: [], apiCalls: [] };
    if (metaAttachment?.body) {
      try {
        meta = JSON.parse(metaAttachment.body.toString('utf-8')) as UiFlowMeta;
      } catch {
        // Ignore malformed attachment.
      }
    }

    const fileBase = path.basename(test.location.file).replace(/\.spec\.tsx?$/, '');
    const suite = safeSlug(fileBase);
    const name = testSlug(test.title);
    const id = `${suite}__${name}`;
    const steps = extractSteps(result.steps);
    const { events, participants, mermaid } = buildUiDiagram(steps, meta.apiCalls);

    this.collected.set(id, {
      id,
      suite,
      suiteTitle: humanizeSuite(fileBase),
      name,
      title: humanizeFlowTitle(test.title),
      category: classifyUiFlow(fileBase, test.title),
      nodeid: `client/test/e2e/${path.basename(test.location.file)} :: ${test.title}`,
      frames: meta.frames,
      steps: steps.map(s => s.title),
      events,
      participants,
      eventCount: events.length,
      mermaid,
    });
  }

  onEnd(result: FullResult): void {
    if (!this.outDir || result.status !== 'passed') return;

    fs.mkdirSync(this.outDir, { recursive: true });

    // Sort deterministically by suite then test title.
    const items = Array.from(this.collected.values()).sort(
      (a, b) => a.suite.localeCompare(b.suite) || a.title.localeCompare(b.title),
    );

    const suitesMap = new Map<string, { id: string; title: string; flows: unknown[] }>();
    for (const item of items) {
      let suite = suitesMap.get(item.suite);
      if (!suite) {
        suite = { id: item.suite, title: item.suiteTitle, flows: [] };
        suitesMap.set(item.suite, suite);
      }
      suite.flows.push({
        id: item.id,
        name: item.name,
        title: item.title,
        category: item.category,
        docstring: '',
        nodeid: item.nodeid,
        participants: item.participants,
        event_count: item.eventCount,
        frames: item.frames,
        events: item.events,
        mermaid: item.mermaid,
      });
    }

    const suites = Array.from(suitesMap.values());
    const manifest = {
      schema_version: 1,
      kind: 'ui-e2e',
      suite_count: suites.length,
      flow_count: items.length,
      suites,
    };

    fs.writeFileSync(
      path.join(this.outDir, 'flows.json'),
      `${JSON.stringify(manifest, null, 2)}\n`,
      'utf-8',
    );
  }
}

export default UiFlowReporter;
