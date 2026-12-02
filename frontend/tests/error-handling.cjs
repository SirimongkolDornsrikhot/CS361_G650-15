const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require('typescript');

const source = fs.readFileSync(path.join(__dirname, '../src/lib/api.ts'), 'utf8');
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText;

const exportsObj = {};
const context = {
  exports: exportsObj,
  module: { exports: exportsObj },
  process: { env: {} },
  Date,
  Math,
  Number,
  Map,
  Set,
  Promise,
  Error,
  require: () => new Proxy({}, { get: () => () => ({}) }),
};
vm.runInNewContext(compiled, context);

const { ApiError, parseRetryAfter, apiErrorMessage } = context.exports;

const fakeResponse = (retryAfter) => ({
  headers: {
    get: (name) => (name.toLowerCase() === 'retry-after' ? retryAfter : null),
  },
});

// Integer and fractional seconds
assert.equal(parseRetryAfter(fakeResponse('45')), 45);
assert.equal(parseRetryAfter(fakeResponse(' 12.1 ')), 13);
assert.equal(parseRetryAfter(fakeResponse('0')), undefined);
assert.equal(parseRetryAfter(fakeResponse('-5')), undefined);
assert.equal(parseRetryAfter(fakeResponse(null)), undefined);
assert.equal(parseRetryAfter(fakeResponse('not-a-date')), undefined);

// HTTP-date (future vs past)
const futureDate = new Date(Date.now() + 30_000).toUTCString();
const parsedFuture = parseRetryAfter(fakeResponse(futureDate));
assert.ok(parsedFuture !== undefined && parsedFuture >= 28 && parsedFuture <= 31, `expected ~30s, got ${parsedFuture}`);

const pastDate = new Date(Date.now() - 10_000).toUTCString();
assert.equal(parseRetryAfter(fakeResponse(pastDate)), undefined);

// apiErrorMessage for 429 with and without retryAfterSeconds
const msgWithSeconds = apiErrorMessage(new ApiError('Rate limited', 429, 60));
assert.ok(msgWithSeconds.includes('60 วินาที'), `expected 60 วินาที in "${msgWithSeconds}"`);

const msgWithoutSeconds = apiErrorMessage(new ApiError('Rate limited', 429));
assert.ok(msgWithoutSeconds.includes('ส่งคำขอบ่อยเกินไป') && !msgWithoutSeconds.includes('undefined'), `unexpected fallback: "${msgWithoutSeconds}"`);

// Existing status messages still intact
assert.equal(apiErrorMessage(new ApiError('Unauthorized', 401)), 'กรุณาเข้าสู่ระบบอีกครั้ง');
assert.equal(apiErrorMessage(new Error('boom')), 'เกิดข้อผิดพลาด กรุณาลองอีกครั้ง');

console.log('PASS: parseRetryAfter and 429 Thai error formatting');
