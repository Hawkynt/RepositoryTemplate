import { test } from 'node:test';
import assert from 'node:assert/strict';
import { markRan } from './mark.js';

test('slow', () => {
  assert.notEqual(process.env.TEST_TIER, 'fast', 'a slow test ran in the fast tier');
  markRan('slow-ran');
});
