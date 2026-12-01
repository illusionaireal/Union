import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { webcrypto } from 'node:crypto';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { api, ApiError } from '../../api/client';
import type { CoreModels, CoreWork, CoreWorkItem, CoreWorkResult, Session, WorkDeliveryMode, WorkIntentStatus } from '../../api/types';
import { WorkPanel } from './WorkPanel';

const workspace = vi.hoisted(() => ({ current: {} as Record<string, unknown> }));
vi.mock('../../app/workspace', () => ({ useWorkspace: () => workspace.current }));

vi.mock('../../api/client', async (original) => ({
  ...(await original<typeof import('../../api/client')>()),
  api: {
    session: vi.fn(),
    coreWork: vi.fn(),
    coreModels: vi.fn(),
    coreMaterials: vi.fn(),
    coreWorkCommand: vi.fn(),
    coreWorkReceipt: vi.fn(),
  },
}));
const session = {
  core_protocol: 'core.au.v1',
  principal_id: 'p1',
  service_instance: 's1',
} as Session;
let work: CoreWork, models: CoreModels;
const receipt = (r: Record<string, unknown>) => ({
  id: String(r.id),
  kind: r.kind,
  organization_id: r.organization_id,
  base_version: r.base_version,
  actor_principal_id: 'p1',
  status: 'succeeded',
  version: 5,
  work_id: (r.data as Record<string, unknown>).work_id,
  message: r.kind === 'start_work_intent' ? '意图已接受' : r.kind === 'decide_work_intent' ? '已记录治理决定' :
    r.kind === 'stop_work_intent' ? '已记录停止' : '登记完成',
  ...(r.kind === 'start_work_intent' ? { intent_id: r.id, attempt_id: 'a1', delivery_mode: (r.data as Record<string, unknown>).delivery_mode } : {}),
  ...(['decide_work_intent', 'stop_work_intent', 'resume_work_intent'].includes(String(r.kind)) ? Object.fromEntries(
    Object.entries(r.data as Record<string, unknown>).filter(([k]) => k !== 'reason')) : {}),
});
function mountNormal() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })}>
      <MemoryRouter><WorkPanel /></MemoryRouter>
    </QueryClientProvider>,
  );
}
async function fill() {
  fireEvent.click(await screen.findByText('提出工作目标'));
  fireEvent.change(screen.getByLabelText('工作标题'), { target: { value: '项目概览' } });
  fireEvent.change(screen.getByLabelText('目标'), { target: { value: '私有目标正文' } });
  const memberName = screen.queryByLabelText('负责 AI 成员名称');
  if (memberName) fireEvent.change(memberName, { target: { value: '研究助手' } });
  await screen.findByRole('option', {name: '授权资料.md · 版本 1'});
  fireEvent.change(screen.getByLabelText('选择业务资料'), { target: { value: `material-${'a'.repeat(32)}:1` } });
  fireEvent.change(screen.getByLabelText('调用上限'), { target: { value: '2' } });
  const button = screen.getByRole('button', { name: '开始工作' });
  await waitFor(() => expect(button).toBeEnabled());
  return button;
}
beforeEach(() => {
  vi.resetAllMocks();
  vi.stubGlobal('crypto', webcrypto);
  sessionStorage.clear();
  workspace.current = { core: { au: { id: 'au-1' } }, session };
  work = {
    protocol: 'core.work.v1',
    organization_id: 'au-1',
    version: 4,
    access: { principal_id: 'p1', can_start: true },
    works: [],
    capabilities: { work_registration: true, execution: 'not_started', autonomous_business: false },
  };
  models = {
    protocol: 'core.models.v1',
    organization_id: 'au-1',
    version: 4,
    access: { principal_id: 'p1', can_configure: true },
    governance_status: 'active',
    document_read_allowed: true,
    connections: [
      {
        id: 'c1',
        name: '当前默认连接',
        revision: 2,
        enabled: true,
        is_default: true,
        profile: 'modeld_grant',
        model: 'model',
      },
    ],
    resources: { grant: null, reserved_calls: 0, plan_max_calls: 10 },
  };
  vi.mocked(api.session).mockResolvedValue(session);
  vi.mocked(api.coreWork).mockImplementation(async () => structuredClone(work));
  vi.mocked(api.coreModels).mockImplementation(async () => structuredClone(models));
  vi.mocked(api.coreMaterials).mockImplementation(async () => ({protocol: 'core.materials.v1',
    organization_id: work.organization_id, version: work.version, access: {principal_id: work.access.principal_id, can_manage: true},
    limits: {bytes_per_material: 65536, materials: 16, total_bytes: 1048576},
    materials: [{id: 'material-' + 'a'.repeat(32), name: '授权资料.md', source: 'paste', scope: 'au_read_only',
      version: 1, sha256: 'b'.repeat(64), bytes: 5, read_allowed: true, created_at: '', reason: '明确只读'}]}));
  vi.mocked(api.coreWorkCommand).mockImplementation(async r => {
    if (r.kind === 'start_work_intent') persistStart(r);
    return { receipt: receipt(r) };
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it('starts a durable intent with one submission from the normal Work route', async () => {
  mountNormal();
  const button = await fill();
  fireEvent.click(button);
  fireEvent.click(button);
  await screen.findByText('意图已接受');
  expect(api.coreWorkCommand).toHaveBeenCalledTimes(1);
  expect(vi.mocked(api.coreWorkCommand).mock.calls[0][0]).toMatchObject({
    id: expect.stringMatching(/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/),
    kind: 'start_work_intent',
    data: { constraints: '', delivery_mode: 'automatic_text', material_version: 1 },
  });
});

it('blocks an oversized UTF-8 start envelope before saving an original ID and keeps the goal', async () => {
  mountNormal();
  const start = await fill();
  const oversizedGoal = '研'.repeat(67000);
  fireEvent.change(screen.getByLabelText('目标'), {target: {value: oversizedGoal}});
  fireEvent.click(start);
  await screen.findByText(/请求超过 200000 UTF-8 字节/);
  expect(screen.getByLabelText('目标')).toHaveValue(oversizedGoal);
  expect(api.coreWorkCommand).not.toHaveBeenCalled();
  expect(Object.keys(sessionStorage).filter(key => key.startsWith('union-work-command:'))).toHaveLength(0);
});

it('restores the work draft and submits the selected delivery mode only after explicit confirmation', async () => {
  const opened = mountNormal();
  await fill();
  fireEvent.change(screen.getByLabelText('约束（选填）'), {target: {value: '只使用本组织的资料'}});
  fireEvent.change(screen.getByLabelText('交付方式'), {target: {value: 'governor_review'}});
  opened.unmount();
  mountNormal();
  fireEvent.click(await screen.findByText('提出工作目标'));
  expect(screen.getByLabelText('工作标题')).toHaveValue('项目概览');
  expect(screen.getByLabelText('目标')).toHaveValue('私有目标正文');
  expect(screen.getByLabelText('约束（选填）')).toHaveValue('只使用本组织的资料');
  expect(api.coreWorkCommand).not.toHaveBeenCalled();
  expect(screen.getByLabelText('交付方式')).toHaveValue('governor_review');
  await screen.findByRole('option', {name: '授权资料.md · 版本 1'});
  fireEvent.change(screen.getByLabelText('选择业务资料'), {target: {value: `material-${'a'.repeat(32)}:1`}});
  const start = screen.getByRole('button', {name: '开始工作'});
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  await screen.findByText('意图已接受');
  expect(api.coreWorkCommand).toHaveBeenCalledTimes(1);
  expect(vi.mocked(api.coreWorkCommand).mock.calls[0][0].data).toMatchObject({delivery_mode: 'governor_review'});
  fireEvent.click(screen.getByRole('button', {name: '提出另一项工作'}));
  expect(screen.getByLabelText('目标')).toHaveValue('');
  expect(screen.getByLabelText('交付方式')).toHaveValue('automatic_text');
});

it('restores the fields of an older work draft that has no delivery mode', async () => {
  const key = 'union-work-draft:' + JSON.stringify(['s1', 'p1', 'au-1', 'goal']);
  sessionStorage.setItem(key, JSON.stringify({
    stamp: '',
    fields: {title: '旧标题', goal: '旧目标', constraints: '旧约束'},
  }));
  mountNormal();
  fireEvent.click(await screen.findByText('提出工作目标'));
  expect(screen.getByLabelText('工作标题')).toHaveValue('旧标题');
  expect(screen.getByLabelText('目标')).toHaveValue('旧目标');
  expect(screen.getByLabelText('约束（选填）')).toHaveValue('旧约束');
  expect(screen.getByLabelText('交付方式')).toHaveValue('automatic_text');
  expect(api.coreWorkCommand).not.toHaveBeenCalled();
});

it('does not restore another principal’s work draft', async () => {
  const opened = mountNormal();
  await fill();
  fireEvent.change(screen.getByLabelText('交付方式'), {target: {value: 'governor_review'}});
  opened.unmount();
  const other = {...session, principal_id: 'p2'};
  workspace.current = {core: {au: {id: 'au-1'}}, session: other};
  work.access.principal_id = 'p2';
  models.access.principal_id = 'p2';
  mountNormal();
  fireEvent.click(await screen.findByText('提出工作目标'));
  expect(screen.getByLabelText('目标')).toHaveValue('');
  expect(screen.getByLabelText('交付方式')).toHaveValue('automatic_text');
});

it('keeps the next unsubmitted goal when an earlier success is rechecked after reload', async () => {
  const opened = mountNormal();
  fireEvent.click(await fill());
  await screen.findByText('意图已接受');
  const original = vi.mocked(api.coreWorkCommand).mock.calls[0][0];
  fireEvent.click(screen.getByRole('button', {name: '提出另一项工作'}));
  fireEvent.change(screen.getByLabelText('目标'), {target: {value: '下一项工作草稿'}});
  fireEvent.change(screen.getByLabelText('交付方式'), {target: {value: 'governor_review'}});
  const previous = work.works[0];
  previous.attempts[0] = {...previous.attempts[0], status: 'closed'};
  previous.attempts.push({...previous.attempts[0], id: 'a2', seq: 2, status: 'running'});
  previous.attempt_ids.push('a2');
  previous.intent = {...previous.intent!, attempt_id: 'a2', authorized_principal_id: 'successor'};
  opened.unmount();
  vi.mocked(api.coreWorkReceipt).mockResolvedValue({receipt: receipt(original)});
  mountNormal();
  fireEvent.click(await screen.findByRole('button', {name: '查询开始工作的原请求'}));
  fireEvent.click(await screen.findByRole('button', {name: '提出另一项工作'}));
  expect(screen.getByLabelText('目标')).toHaveValue('下一项工作草稿');
  expect(screen.getByLabelText('交付方式')).toHaveValue('governor_review');
  expect(api.coreWorkCommand).toHaveBeenCalledTimes(1);
});

it('recovers an uncertain start across service restart by original intent ID without posting again', async () => {
  vi.mocked(api.coreWorkCommand).mockRejectedValue(new Error('连接中断'));
  const view = mountNormal();
  const button = await fill();
  fireEvent.change(screen.getByLabelText('约束（选填）'), { target: { value: '只用这份资料' } });
  fireEvent.change(screen.getByRole('combobox', { name: '交付方式' }), { target: { value: 'governor_review' } });
  fireEvent.click(button);
  await screen.findByText('连接中断');
  const original = vi.mocked(api.coreWorkCommand).mock.calls[0][0];
  expect(original.data).toMatchObject({ constraints: '只用这份资料', delivery_mode: 'governor_review' });
  expect(JSON.stringify(sessionStorage)).toContain(String(original.id));
  const refs = Object.keys(sessionStorage).filter(key => key.startsWith('union-work-command:'));
  expect(refs.map(key => sessionStorage.getItem(key)).join()).not.toMatch(/只用这份资料|私有目标正文/);
  view.unmount();
  persistStart(original, 'running');
  work.access.can_start = false;
  const restarted = { ...session, service_instance: 's2' };
  workspace.current = { core: { au: { id: 'au-1' } }, session: restarted };
  vi.mocked(api.session).mockResolvedValue(restarted);
  vi.mocked(api.coreWorkReceipt).mockResolvedValue({ receipt: receipt(original) });
  mountNormal();
  fireEvent.click(await screen.findByRole('button', { name: '查询开始工作的原请求' }));
  await screen.findByText('意图已接受');
  expect(api.coreWorkReceipt).toHaveBeenCalledWith('au-1', original.id);
  expect(api.coreWorkCommand).toHaveBeenCalledTimes(1);
});

it.each([
  [400, 'invalid_request'],
  [403, 'not_authorized'],
] as const)('preserves the start draft after direct HTTP %i refusal and requires a new explicit ID', async (status, code) => {
  vi.mocked(api.coreWorkCommand).mockRejectedValueOnce(new ApiError('服务器明确拒绝请求', status, code));
  mountNormal();
  const start = await fill();
  fireEvent.change(screen.getByLabelText('约束（选填）'), { target: { value: '保留原约束' } });
  fireEvent.change(screen.getByLabelText('交付方式'), { target: { value: 'governor_review' } });
  fireEvent.click(start);
  await screen.findByText('服务器明确拒绝请求');
  expect(screen.getByRole('button', {name: '查询开始工作的原请求'})).toBeEnabled();
  fireEvent.click(screen.getByRole('button', {name: '返回工作目标'}));
  expect(screen.getByLabelText('目标')).toHaveValue('私有目标正文');
  expect(screen.getByLabelText('约束（选填）')).toHaveValue('保留原约束');
  expect(screen.getByLabelText('交付方式')).toHaveValue('governor_review');
  fireEvent.change(screen.getByLabelText('目标'), { target: { value: '修正后的工作目标' } });
  expect(screen.getByLabelText('目标')).toHaveValue('修正后的工作目标');
  expect(api.coreWorkCommand).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText('提出工作目标'));
  const retry = screen.getByRole('button', {name: '开始工作'});
  await waitFor(() => expect(retry).toBeEnabled());
  fireEvent.click(retry);
  await screen.findByText('意图已接受');
  const requests = vi.mocked(api.coreWorkCommand).mock.calls.map(([r]) => r);
  expect(requests).toHaveLength(2);
  expect(requests[1].id).not.toBe(requests[0].id);
  expect(requests[1].data).toMatchObject({goal: '修正后的工作目标', constraints: '保留原约束'});
  for (const request of requests) expect(request.data).toMatchObject({delivery_mode: 'governor_review'});
  expect(JSON.stringify(sessionStorage)).toContain(String(requests[0].id));
});

it('keeps the original start unresolved when only its later Work read is invalid', async () => {
  vi.mocked(api.coreWorkCommand).mockImplementationOnce(async r => {
    persistStart(r);
    vi.mocked(api.coreWork).mockRejectedValueOnce(new ApiError('提交后的读取失败', 400, 'invalid_request'));
    return { receipt: receipt(r) };
  });
  mountNormal();
  fireEvent.click(await fill());
  await screen.findByText('提交后的读取失败');
  expect(screen.getByRole('button', {name: '查询开始工作的原请求'})).toBeEnabled();
  expect(screen.queryByRole('button', {name: '返回工作目标'})).toBeNull();
  expect(api.coreWorkCommand).toHaveBeenCalledTimes(1);
});

it.each([401, 403])('keeps a direct HTTP %i without a Core code unresolved', async status => {
  vi.mocked(api.coreWorkCommand).mockRejectedValueOnce(new ApiError('中间服务返回错误', status));
  mountNormal();
  fireEvent.click(await fill());
  await screen.findByText('中间服务返回错误');
  expect(screen.getByRole('button', {name: '查询开始工作的原请求'})).toBeEnabled();
  expect(screen.queryByRole('button', {name: '返回工作目标'})).toBeNull();
  expect(api.coreWorkCommand).toHaveBeenCalledTimes(1);
});

it.each([
  [400, 'invalid_request'],
  [401, 'not_authenticated'],
  [403, 'not_authorized'],
] as const)('retains a verified original start after a late HTTP %i refusal', async (status, code) => {
  let fail!: (reason: Error) => void;
  vi.mocked(api.coreWorkCommand).mockImplementationOnce(() => new Promise((_resolve, reject) => {fail = reject;}));
  mountNormal();
  fireEvent.click(await fill());
  await waitFor(() => expect(api.coreWorkCommand).toHaveBeenCalledTimes(1));
  const original = vi.mocked(api.coreWorkCommand).mock.calls[0][0];
  persistStart(original);
  vi.mocked(api.coreWorkReceipt).mockResolvedValue({receipt: receipt(original)});
  fireEvent.click(await screen.findByRole('button', {name: '查询开始工作的原请求'}));
  await screen.findByText('意图已接受');
  fail(new ApiError('迟到的命令拒绝', status, code));
  await waitFor(() => expect(screen.getByRole('button', {name: '提出另一项工作'})).toBeEnabled());
  expect(screen.queryByText('迟到的命令拒绝')).toBeNull();
  expect(JSON.stringify(sessionStorage)).not.toContain('refusedBeforeAcceptance');
});

const candidate: CoreWorkResult = { id: 'result-1', seq: 1, title: '可读候选', sha256: 'c'.repeat(64), bytes: 4,
  status: 'candidate', sources: ['work-1#1'], created_at: '', adopted_at: null };
const decision = { result_id: candidate.id, result_seq: candidate.seq, sha256: candidate.sha256,
  input_cursor: 2, authorized_principal_id: 'p1' };
function workItem(overrides: Partial<CoreWorkItem> = {}): CoreWorkItem {
  return {
    id: 'work-1', title: '原工作', goal: '说明资料', status: 'pending', version: 1, max_calls: 2,
    materials_root: null, created_at: '', responsible: { member_id: 'm1', name: '研究成员', binding_id: 'b1', duty: '研究' },
    definition: { id: 'd1', version: 1, connection_id: 'c1', model: 'model', tools: [] },
    mandate: { id: 'ma1', version: 1, actions: [], active: true }, attempt_ids: ['a1'], result_ids: [],
    tool_calls: [], attempts: [{ id: 'a1', seq: 1, status: 'running', outcome: null, started_at: '', ended_at: null, owner_principal_id: 'p1' }],
    steps: [], budget: { max_calls: 2, reserved: 0, used: 1 },
    materials: { reference: null, available: false, documents: 0 }, results: [], input_seq: 0,
    ...overrides,
  };
}
function persistStart(request: Record<string, unknown>, status: WorkIntentStatus = 'accepted') {
  const data = request.data as Record<string, string>;
  work.works.push(workItem({
    id: data.work_id,
    intent: { id: String(request.id), status, delivery_mode: data.delivery_mode as WorkDeliveryMode,
      authorized_principal_id: 'p1', attempt_id: 'a1', reason: '原执行待推进' },
  }));
  work.version++;
}
function managedWork(status: WorkIntentStatus = 'awaiting_decision') {
  work.access.can_manage_results = true;
  work.works = [workItem({
    attempts: [], result_ids: [candidate.id], results: [candidate], input_seq: 2,
    intent: { id: 'intent-1', status, delivery_mode: 'governor_review', authorized_principal_id: 'p1',
      attempt_id: 'a1', reason: '等待核对候选覆盖的输入', decision },
  })];
}

it('keeps the original start unresolved when the accepted receipt names a different attempt', async () => {
  vi.mocked(api.coreWorkCommand).mockImplementationOnce(async r => {
    persistStart(r, 'running');
    return { receipt: { ...receipt(r), attempt_id: 'different-attempt' } };
  });
  mountNormal();
  fireEvent.click(await fill());
  await screen.findByText(/回执与原工作不匹配/);
  expect(screen.getByRole('button', {name: '查询开始工作的原请求'})).toBeEnabled();
  expect(screen.queryByRole('button', {name: '提出另一项工作'})).toBeNull();
  expect(api.coreWorkCommand).toHaveBeenCalledTimes(1);
});

it('uses the projected candidate for one explicit decision and links to the scoped reader', async () => {
  managedWork();
  vi.mocked(api.coreWorkCommand).mockImplementation(async r => {
    const item = work.works[0];
    item.intent!.status = 'delivered';
    item.status = 'delivered';
    item.delivered_result_id = candidate.id;
    item.results = [{ ...candidate, status: 'adopted' }];
    work.version++;
    return { receipt: receipt(r) };
  });
  mountNormal();
  await screen.findByText('等待治理决定');
  expect(screen.getByRole('link', {name: '阅读与下载'})).toHaveAttribute('href', '/au/au-1/work/work-1/results/result-1');
  expect(screen.queryByText('已交付')).toBeNull();
  expect(screen.queryByRole('button', {name: '开始执行'})).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: '批准并交付此成果'}));
  await waitFor(() => expect(api.coreWorkCommand).toHaveBeenCalledWith(expect.objectContaining({
    kind: 'decide_work_intent', base_version: 4,
    data: { work_id: 'work-1', intent_id: 'intent-1', result_id: candidate.id, result_seq: candidate.seq,
      sha256: candidate.sha256, input_cursor: 2, reason: expect.any(String) },
  })));
  expect(api.coreWorkCommand).toHaveBeenCalledTimes(1);
  await screen.findByText('已记录治理决定');
  expect(await screen.findByText('已交付')).toBeVisible();
  expect(screen.queryByRole('button', {name: '批准并交付此成果'})).toBeNull();
});

it('stops the original intent without a manual finish or remote cancellation claim', async () => {
  managedWork('waiting_unknown');
  work.works[0].budget.reserved = 1;
  vi.mocked(api.coreWorkCommand).mockImplementation(async r => {
    work.works[0].intent!.status = 'stopped';
    work.works[0].intent!.reason = '未决原请求和预算仍须核对';
    work.version++;
    return { receipt: receipt(r) };
  });
  mountNormal();
  fireEvent.click(await screen.findByRole('button', {name: '停止工作'}));
  await waitFor(() => expect(api.coreWorkCommand).toHaveBeenCalledWith(expect.objectContaining({
    kind: 'stop_work_intent', base_version: 4,
    data: { work_id: 'work-1', intent_id: 'intent-1', reason: expect.any(String) },
  })));
  expect(api.coreWorkCommand).toHaveBeenCalledTimes(1);
  await screen.findByText('已记录停止');
  expect(await screen.findByText('已停止后续推进')).toBeVisible();
  expect(screen.getByText(/1 已预约/)).toBeVisible();
  expect(screen.queryByText('已交付')).toBeNull();
});

it('explicitly reapproves the same AI Work after the original reservation is resolved', async () => {
  managedWork('blocked');
  work.works[0].intent!.can_resume = true;
  vi.mocked(api.coreWorkCommand).mockImplementationOnce(async r => {
    work.works[0].intent = { ...work.works[0].intent!, status: 'accepted', attempt_id: 'a2', can_resume: false };
    work.version++;
    return {receipt: {...receipt(r), attempt_id: 'a2'}};
  });
  mountNormal();
  fireEvent.click(await screen.findByRole('button', {name: '批准接收者续作'}));
  await waitFor(() => expect(api.coreWorkCommand).toHaveBeenCalledWith(expect.objectContaining({kind: 'resume_work_intent',
    data: {work_id: 'work-1', intent_id: 'intent-1', reason: expect.any(String)}})));
  expect(api.coreWorkCommand).toHaveBeenCalledTimes(1);
});

it('withholds candidate approval when the projection reports newer input', async () => {
  managedWork();
  work.works[0].input_seq = 3;
  mountNormal();
  await screen.findByText('等待治理决定');
  expect(screen.queryByRole('button', {name: '批准并交付此成果'})).toBeNull();
  expect(screen.getByRole('link', {name: '阅读与下载'})).toBeVisible();
  expect(api.coreWorkCommand).not.toHaveBeenCalled();
});

it('explains when the current viewer cannot approve and preserves the candidate link', async () => {
  managedWork();
  work.works[0].intent!.decision = { ...decision, authorized_principal_id: 'another-principal' };
  mountNormal();
  await screen.findByText('当前身份不能批准此候选，等待有权治理者处理。');
  expect(screen.queryByRole('button', {name: '批准并交付此成果'})).toBeNull();
  expect(screen.getByRole('link', {name: '阅读与下载'})).toBeVisible();
});

it('keeps legacy manual commands unavailable for managed Work', async () => {
  managedWork('accepted');
  work.works[0].results = [];
  work.works[0].result_ids = [];
  mountNormal();
  await screen.findByText('原工作');
  expect(screen.queryByRole('button', {name: '准备本轮执行'})).toBeNull();
});

it.each([
  ['批准并交付此成果', '批准交付', 400, 'invalid_request'],
  ['停止工作', '停止工作', 403, 'not_authorized'],
] as const)('restores the %s action only after a definite refusal', async (action, label, status, code) => {
  managedWork();
  vi.mocked(api.coreWorkCommand).mockRejectedValueOnce(new ApiError('操作明确被拒绝', status, code));
  mountNormal();
  fireEvent.click(await screen.findByRole('button', {name: action}));
  await screen.findByText('操作明确被拒绝');
  expect(screen.getByRole('button', {name: `查询${label}的原请求`})).toBeEnabled();
  fireEvent.click(screen.getByRole('button', {name: `重新核对${label}`}));
  expect(screen.getByRole('button', {name: action})).toBeEnabled();
  expect(api.coreWorkCommand).toHaveBeenCalledTimes(1);
});

it('defaults to the current AU responsibility and sends its real identifiers and versions', async () => {
  work.ai_responsibilities = [{member_id: 'member-existing', name: '原助手', binding_id: 'binding-existing',
    binding_version: 2, definition_id: 'definition-existing', definition_version: 3,
    connection_id: 'c1', connection_revision: 2, tools: ['read_document']}];
  mountNormal();
  fireEvent.click(await fill());
  await screen.findByText('意图已接受');
  expect(api.coreWorkCommand).toHaveBeenCalledWith(expect.objectContaining({data: expect.objectContaining({
    member_id: 'member-existing', member_name: '原助手', binding_id: 'binding-existing',
    definition_id: 'definition-existing', expected_binding_version: 2, expected_definition_version: 3,
  })}));
});

it('submits only the explicitly selected material IDs and versions', async () => {
  const materialRead = api.coreMaterials;
  const base = await materialRead('au-1');
  const second = {...base.materials[0], id: 'material-' + 'c'.repeat(32), version: 2, name: '第二份.csv'};
  const third = {...base.materials[0], id: 'material-' + 'd'.repeat(32), name: '未选第三份.json'};
  vi.mocked(api.coreMaterials).mockResolvedValue({...base, materials: [...base.materials, second, third]});
  mountNormal();
  const button = await fill();
  fireEvent.click(await screen.findByRole('checkbox', {name: '第二份.csv'}));
  fireEvent.click(button);
  await screen.findByText('意图已接受');
  expect(api.coreWorkCommand).toHaveBeenCalledTimes(1);
  expect(api.coreWorkCommand).toHaveBeenCalledWith(expect.objectContaining({ data: expect.objectContaining({
    materials_root: base.materials[0].id, material_version: 1, additional_materials: [{id: second.id, version: 2}],
  }) }));
});
