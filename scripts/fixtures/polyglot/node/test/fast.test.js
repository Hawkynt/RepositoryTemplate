import { test } from 'node:test';
import assert from 'node:assert/strict';
import { markRan } from './mark.js';

test('fast', () => {
  assert.ok(['fast', 'full'].includes(process.env.TEST_TIER));
  markRan('fast-ran');
});
