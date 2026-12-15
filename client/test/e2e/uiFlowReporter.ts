import fs from 'node:fs';
import path from 'node:path';
import type { FullResult, Reporter, Suite, TestCase, TestResult, TestStep } from '@playwright/test/reporter';
import { safeSlug, testSlug, type RecordedApiCall, type StoryboardFrame, type UiFlowMeta } from './uiFlowRecorder';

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
  const words = stem.replace(/[-_]+/g, ' ').trim();
  return words ? words[0].toUpperCase() + words.slice(1) : stem;
}

function extractSuiteTitle(test: TestCase, fileBase: string): string {
  const filePath = test.location.file;
  const fileName = path.basename(filePath);
  let cur: Suite | undefined = test.parent;
  while (cur) {
    if (cur.type === 'describe') {
      const title = cur.title.trim();
      if (title && title !== fileName && title !== filePath) {
        return title;
      }
    }
    cur = cur.parent;
  }
  return humanizeSuite(fileBase);
}

function humanizeFlowTitle(rawTitle: string): string {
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
  if (
    suite === 'session-tokens'
    || lower.includes('x-session-token')
    || lower.includes('session token')
    || lower.includes('isolated')
  ) {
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
    || lower.includes('disable')
    || lower.includes('blocked')
    || lower.includes('invalid')
  ) {
    return 'validation';
  }
  if (
    suite === 'error'
    || lower.includes('failure')
    || lower.includes('fails')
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
      suiteTitle: extractSuiteTitle(test, fileBase),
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
