import { writeFileSync } from 'node:fs';
import { join } from 'node:path';

export const markRan = (name) => writeFileSync(join(process.env.TEST_RESULTS_DIR, name), 'ran\n');
