const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');
const source = fs.readFileSync('lib/configPatch.ts', 'utf8');
const sandbox = { exports: {} };
vm.runInNewContext(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText, sandbox);
const { buildConfigPatch } = sandbox.exports;
const initial = { models: { llm: 'qwen3.5-plus' }, api_providers: { common: { proxy: '' }, aihubmix: { api_key: '***', enable_proxy: false } } };
const draft = structuredClone(initial);
draft.api_providers.aihubmix.enable_proxy = true;
const patch = JSON.parse(JSON.stringify(buildConfigPatch(initial, draft)));
assert.deepEqual(patch, { api_providers: { aihubmix: { enable_proxy: true } } });
// A page opened before an external model switch must not write its old model back.
const server = { ...initial, models: { llm: 'aihubmix/qwen3.5-plus' } };
const merged = { ...server, ...patch };
assert.equal(merged.models.llm, 'aihubmix/qwen3.5-plus');
assert.deepEqual(JSON.parse(JSON.stringify(buildConfigPatch(initial, initial))), {});
const explicit = structuredClone(initial);
explicit.models.llm = 'aihubmix/qwen3.5-plus';
explicit.api_providers.aihubmix.api_key = '';
assert.deepEqual(JSON.parse(JSON.stringify(buildConfigPatch(initial, explicit))), {
  models: { llm: 'aihubmix/qwen3.5-plus' }, api_providers: { aihubmix: { api_key: '' } },
});
console.log('PASS: stale page preserves new models; explicit edits and key clearing still save.');
