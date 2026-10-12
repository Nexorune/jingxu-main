const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const cache = new Map();
function load(file) {
  if (cache.has(file)) return cache.get(file).exports;
  const module = { exports: {} };
  cache.set(file, module);
  const source = ts.transpileModule(fs.readFileSync(file, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true },
  }).outputText;
  vm.runInNewContext(source, {
    module, exports: module.exports, process, console,
    require(id) {
      if (!id.startsWith('.') && !id.startsWith('@/')) return require(id);
      const base = id.startsWith('@/') ? path.resolve(id.slice(2)) : path.resolve(path.dirname(file), id);
      const resolved = [base, `${base}.ts`, `${base}.tsx`].find(candidate => fs.existsSync(candidate) && fs.statSync(candidate).isFile());
      if (!resolved) throw new Error(`Missing local module: ${id}`);
      return load(resolved);
    },
  }, { filename: file });
  return module.exports;
}
const ReferenceStage = load(path.resolve('components/stages/ReferenceStage.tsx')).default;
function renderScene(scene) {
  return renderToStaticMarkup(React.createElement(ReferenceStage, {
    state: { status: 'waiting', progress: 0, progressMessage: '', error: null, artifact: { scenes: [{
      id: 'shot_1', name: '片段 1', description: '参考图', selected: '', versions: ['/old.png'],
      status: 'failed', ...scene,
    }] } },
    sessionId: 'offline-test', isRunning: false, hasPendingItems: true,
    onConfirm() {}, onIntervene() {}, onRegenerate() {},
  }));
}
const pending = renderScene({ error: '查询超时，任务仍可能进行中', task_id: 'existing-task', recoverable: true });
assert.match(pending, /查询已有任务/);
assert.match(pending, /existing-task/);
assert.match(pending, /查询超时，任务仍可能进行中/);
assert.match(pending, /历史版本尚未选用/);
assert.doesNotMatch(pending, /ring-3 ring-emerald-500/, '未验收历史版本不能默认选中');
const unknown = renderScene({ error: '提交结果未知', error_code: 'submission_unknown', recoverable: false });
const unknownButtons = [...unknown.matchAll(/<button\b([^>]*)>([\s\S]*?)<\/button>/g)]
  .filter(button => button[2].includes('提交结果待核查'));
assert.equal(unknownButtons.length, 2);
for (const button of unknownButtons) assert.match(button[1], /disabled/, '未知提交结果不得触发再次生成');
assert.doesNotMatch(unknown, /继续生成/, '全阶段按钮不能绕过单卡未知提交保护');
assert.match(unknown, /上传照片/, '仍允许手动提供图片');
const rejected = renderScene({ error: '图像未通过内容审核', error_code: 'output_policy_violation', recoverable: false });
assert.match(rejected, /平台内容审核未通过，已停止自动重试/);
console.log('PASS: real reference component shows errors/task recovery, blocks unknown resubmission, and leaves history unselected.');
