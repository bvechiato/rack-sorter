import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import type { Page, TestInfo } from '@playwright/test';
import type { CapturedRequest, MockAppApi } from './mockApi';

export interface StoryboardFrame {
  src: string;
  caption: string;
}

export interface RecordedApiCall {
  endpoint: string;
  method: string;
  path: string;
  detail: string;
  timestamp: number;
}

export interface UiFlowMeta {
  frames: StoryboardFrame[];
  apiCalls: RecordedApiCall[];
}

export function safeSlug(value: string): string {
  return value.replace(/[^A-Za-z0-9_.-]+/g, '_').replace(/^[._]+|[._]+$/g, '') || 'flow';
}

export function testSlug(title: string): string {
  const slug = safeSlug(title);
  if (slug.length <= 80) return slug;
  const suffix = crypto.createHash('sha256').update(title).digest('hex').slice(0, 8);
  return `${slug.slice(0, 71)}_${suffix}`;
}

function truncate(text: string, limit = 280): string {
  const compact = text.replace(/\s+/g, ' ').trim();
  return compact.length <= limit ? compact : `${compact.slice(0, limit - 1)}…`;
}

function formatRequestDetail(req: CapturedRequest): string {
  const lines = [`${req.method} ${req.path}`];
  const queryKeys = Object.keys(req.query);
  if (queryKeys.length > 0) {
    lines.push(`query: ${JSON.stringify(req.query)}`);
  }
  if (req.endpoint === 'analyze') {
    lines.push('multipart/form-data (image file)');
  } else if (req.body !== null && req.body !== undefined) {
    lines.push(truncate(typeof req.body === 'string' ? req.body : JSON.stringify(req.body), 280));
  }
  return lines.join('\n');
}

const MAX_INTERMEDIATE_FRAMES = 6;

export function attachUiFlowRecorder(
  page: Page,
  api: MockAppApi,
  testInfo: TestInfo,
  outDir: string,
): { finish: () => Promise<void> } {
  const suiteSlug = safeSlug(path.basename(testInfo.file, path.extname(testInfo.file)));
  const slug = testSlug(testInfo.title);
  const relDir = path.join('screenshots', suiteSlug, slug);
  const absDir = path.join(outDir, relDir);
  // Clear any leftover frames from an earlier failed retry attempt.
  fs.rmSync(absDir, { recursive: true, force: true });

  const frames: StoryboardFrame[] = [];
  const apiCalls: RecordedApiCall[] = [];
  let lastHash = '';
  let queue: Promise<void> = Promise.resolve();
  let stopped = false;

  const captureFrame = (caption: string, isFinal = false) => {
    queue = queue.then(async () => {
      if (stopped && !isFinal) return;
      if (!isFinal && frames.length >= MAX_INTERMEDIATE_FRAMES) return;
      if (page.isClosed()) return;
      try {
        if (!isFinal) {
          await page.waitForTimeout(60);
        }
        if (page.isClosed()) return;
        const buf = await page.screenshot({ type: 'jpeg', quality: 55, animations: 'disabled', timeout: 5000 });
        const digest = crypto.createHash('sha256').update(buf).digest('hex');
        // Skip pixel-identical consecutive frames (e.g. final state matching previous capture).
        if (digest === lastHash && frames.length > 0) return;
        lastHash = digest;
        fs.mkdirSync(absDir, { recursive: true });
        const fileName = `frame-${String(frames.length + 1).padStart(2, '0')}.jpg`;
        fs.writeFileSync(path.join(absDir, fileName), buf);
        frames.push({
          src: `${relDir.split(path.sep).join('/')}/${fileName}`,
          caption,
        });
      } catch {
        // Page may navigate or close mid-capture; never fail a test over a screenshot.
      }
    });
  };

  let capturedInitialLoad = false;
  page.on('load', () => {
    if (!capturedInitialLoad) {
      capturedInitialLoad = true;
      captureFrame('Initial view');
    }
  });

  api.onCapture = (req: CapturedRequest) => {
    apiCalls.push({
      endpoint: req.endpoint,
      method: req.method,
      path: req.path,
      detail: formatRequestDetail(req),
      timestamp: Date.now(),
    });
    // Skip noisy background /feedback/last polls for intermediate frames.
    if (req.endpoint !== 'feedbackLast') {
      captureFrame(`After ${req.method} ${req.path}`);
    }
  };

  return {
    async finish() {
      stopped = true;
      await queue;
      captureFrame('Final state', true);
      await queue;
      if (frames.length === 0 && !page.isClosed()) {
        await page.waitForTimeout(50);
        captureFrame('Final state', true);
        await queue;
      }
      const meta: UiFlowMeta = { frames, apiCalls };
      await testInfo.attach('ui-flow-meta', {
        body: Buffer.from(JSON.stringify(meta)),
        contentType: 'application/json',
      });
    },
  };
}
