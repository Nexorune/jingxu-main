const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');
const sandbox = { exports: {} };
vm.runInNewContext(ts.transpileModule(fs.readFileSync('lib/workflowAssets.ts', 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS },
}).outputText, sandbox);
const { mergeAssetUpdateItem, startArtifactItems, failArtifactItems, mergeBackgroundArtifact, referenceRetryLabel } = sandbox.exports;
const oldImage = { id: 'a', selected: 'old.png', versions: ['old.png'], status: 'done' };
const failure = mergeAssetUpdateItem(oldImage, {
  id: 'a', status: 'failed', selected: '', error: '等待结果超时',
  error_code: 'task_pending', task_id: 'task-1', task_model: 'seedream', recoverable: true,
});
assert.equal(failure.status, 'failed', '旧图不能掩盖本次生成失败');
assert.equal(failure.selected, '', '后端撤销验收必须清除旧选择');
assert.equal(failure.error, '等待结果超时');
assert.equal(failure.task_id, 'task-1');
assert.equal(failure.recoverable, true);
assert.deepEqual(Array.from(failure.versions), ['old.png']);
const cards = { scenes: [oldImage, { id: 'b', status: 'running', versions: ['b-new.png'], selected: '' }] };
const running = startArtifactItems(cards, { scenes: ['a'] });
assert.equal(running.scenes[0].status, 'running');
const interrupted = failArtifactItems(running, { scenes: ['a'] }, '事件流中断');
assert.equal(interrupted.scenes[0].status, 'failed');
assert.equal(interrupted.scenes[0].error_code, 'submission_unknown', '丢失事件流且无任务编号时必须先核查，禁止盲目重发');
assert.equal(interrupted.scenes[1].status, 'running', '其他卡片不得被中断');
const recovered = mergeBackgroundArtifact(cards, { scenes: [failure, { id: 'b', status: 'done', versions: ['b-old.png'] }] }, { scenes: ['a'] });
assert.equal(recovered.scenes[0].status, 'failed');
assert.equal(recovered.scenes[1].status, 'running', '旧快照不得覆盖其他卡片进度');
assert.deepEqual(Array.from(recovered.scenes[1].versions), ['b-new.png']);
const afterSuccess = failArtifactItems({ scenes: [oldImage] }, { scenes: ['a'] }, '其他卡片失败');
assert.equal(afterSuccess.scenes[0].status, 'done', '已完成卡片不得因流结束失败被撤销');
const resume = failArtifactItems({ scenes: [{ id: 'a', status: 'running', task_id: 'existing' }] }, { scenes: ['a'] }, '连接中断');
assert.equal(resume.scenes[0].recoverable, true);
assert.equal(resume.scenes[0].task_id, 'existing');
assert.equal(referenceRetryLabel(resume.scenes[0]), '查询已有任务');
assert.equal(referenceRetryLabel({ error_code: 'submission_unknown', recoverable: false }), '提交结果待核查');
assert.equal(referenceRetryLabel({ error_code: 'output_policy_violation', recoverable: false }), '点击重试');
const rejected = failArtifactItems(running, { scenes: ['a'] }, '密钥无效 (HTTP 401)');
assert.equal(rejected.scenes[0].error_code, 'request_rejected');
assert.equal(rejected.scenes[0].recoverable, false);
const previousDone = startArtifactItems({ scenes: [{ id: 'a', status: 'done', task_id: 'old-task', task_model: 'old-model', recoverable: false }] }, { scenes: ['a'] });
assert.equal(previousDone.scenes[0].task_id, null, '新请求不可复用旧已完成任务编号');
assert.equal(previousDone.scenes[0].task_model, null);
const freshFailure = failArtifactItems(previousDone, { scenes: ['a'] }, '连接中断');
assert.equal(freshFailure.scenes[0].error_code, 'submission_unknown');
assert.equal(freshFailure.scenes[0].recoverable, false);
const existingPending = startArtifactItems({ scenes: [{ id: 'a', status: 'failed', task_id: 'pending-task', task_model: 'seedream', recoverable: true }] }, { scenes: ['a'] });
assert.equal(existingPending.scenes[0].task_id, 'pending-task');
assert.equal(existingPending.scenes[0].recoverable, true);
console.log('PASS: reference failure stays failed, retains task metadata and browsable history.');

async function testTruncatedStream() {
  const apiSandbox = { exports: {}, process, TextDecoder };
  vm.runInNewContext(ts.transpileModule(fs.readFileSync('lib/workflowApi.ts', 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS },
  }).outputText, apiSandbox);
  const { parseStreamEvents } = apiSandbox.exports;
  const response = new Response(JSON.stringify({ type: 'progress', percent: 20 }) + '\n');
  let streamError;
  try {
    for await (const event of parseStreamEvents(response)) assert.equal(event.type, 'progress');
  } catch (error) { streamError = error; }
  assert.match(streamError?.message || '', /阶段事件流提前结束/, '真实正常EOF但缺终止事件必须报错');
  const pending = startArtifactItems({ scenes: [{ id: 'a', status: 'failed', task_id: 'active-task', recoverable: true }] }, { scenes: ['a'] });
  const withId = failArtifactItems(pending, { scenes: ['a'] }, streamError.message);
  assert.equal(withId.scenes[0].status, 'failed');
  assert.equal(withId.scenes[0].recoverable, true);
  const withoutId = failArtifactItems(previousDone, { scenes: ['a'] }, streamError.message);
  assert.equal(withoutId.scenes[0].status, 'failed');
  assert.equal(withoutId.scenes[0].error_code, 'submission_unknown');
  const complete = new Response(JSON.stringify({ type: 'stage_complete' }));
  let completed = false;
  for await (const event of parseStreamEvents(complete)) completed = event.type === 'stage_complete';
  assert.equal(completed, true, '含终止事件且无尾换行的合法流仍正常结束');
  console.log('PASS: real truncated stream reaches failure cleanup; only pending task IDs survive regeneration.');
}
testTruncatedStream().catch(error => { console.error(error); process.exitCode = 1; });
