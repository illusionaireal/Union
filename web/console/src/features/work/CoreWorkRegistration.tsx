import { useQuery } from '@tanstack/react-query';
import { useEffect, useId, useState } from 'react';
import { api } from '../../api/client';
import { useWorkCommand, WorkScopeLost, type WorkScope } from './useWorkCommand';
import { useWorkDraft } from './useWorkDraft';
import { MaterialPicker } from '../materials/MaterialPicker';
import { checkMaterials, useMaterials } from '../materials/useMaterials';
import type { BusinessMaterial, CoreWorkResponsibility, WorkDeliveryMode } from '../../api/types';

const emptyGoal = {title: '', goal: '', constraints: ''};
type GoalDraft = typeof emptyGoal & {deliveryMode?: WorkDeliveryMode};

export function CoreWorkRegistration({
  scope,
  canStart,
  responsibilities = [],
  onAccessLost,
  durableIntent = false,
}: {
  scope: WorkScope;
  canStart: boolean;
  responsibilities?: CoreWorkResponsibility[];
  onAccessLost: () => void;
  durableIntent?: boolean;
}) {
  const command = useWorkCommand(scope, onAccessLost, durableIntent ? {kind: 'start_work_intent'} : undefined);
  const models = useQuery({
    queryKey: ['work-registration-models', scope],
    queryFn: ({ signal }) => api.coreModels(scope.organizationId, signal),
    enabled: canStart,
  });
  const {fields: editedGoal, update: updateGoal, clear: clearGoal, markSubmitted} = useWorkDraft<GoalDraft>(scope, ['goal'], emptyGoal, '', durableIntent);
  const acceptedId = durableIntent && command.reference?.resolved && command.reference.outcome === 'succeeded' ? command.reference.id : undefined;
  useEffect(() => {
    if (acceptedId) clearGoal(acceptedId);
  }, [acceptedId, clearGoal]);
  const deliveryMode = editedGoal.deliveryMode === 'governor_review' ? 'governor_review' : 'automatic_text';
  const deliveryModeId = useId();
  const [member, setMember] = useState('AI 助手'),
    [materials, setMaterials] = useState<BusinessMaterial | null>(null);
  const materialRead = useMaterials(scope);
  const [additional, setAdditional] = useState<BusinessMaterial[]>([]);
  const selectedMaterial = !materialRead.error ? materialRead.data?.materials.find(item =>
    item.id === materials?.id && item.version === materials.version && item.sha256 === materials.sha256 && item.read_allowed) : undefined;
  const [maxCalls, setMaxCalls] = useState('2');
  const [tools, setTools] = useState(['read_document']);
  const [bindingId, setBindingId] = useState<string>();
  const modelRead = models.data;
  const connection = modelRead?.connections.find((c) => c.is_default && c.enabled);
  const available = responsibilities.filter(item => item.connection_id === connection?.id && item.connection_revision === connection?.revision);
  const selectedBindingId = bindingId ?? available[0]?.binding_id ?? '';
  const responsible = available.find(item => item.binding_id === selectedBindingId);
  const selectedTools = responsible?.tools ?? tools;
  const extraOptions = materialRead.data?.materials.filter(item => item.read_allowed && item.id !== selectedMaterial?.id) ?? [];
  const extraCurrent = additional.every(item => extraOptions.some(option => option.id === item.id && option.version === item.version && option.sha256 === item.sha256));
  const matches =
    modelRead?.protocol === 'core.models.v1' &&
    modelRead.organization_id === scope.organizationId &&
    modelRead.access.principal_id === scope.principalId;
  const calls = Number(maxCalls);
  const ready =
    canStart &&
    !models.error &&
    matches &&
    connection &&
    (!durableIntent || (modelRead.access.can_configure && modelRead.governance_status === 'active' && editedGoal.constraints.length <= 4096)) &&
    modelRead.document_read_allowed &&
    editedGoal.title.trim() &&
    editedGoal.goal.trim() &&
    (selectedBindingId ? responsible : member.trim()) &&
    selectedMaterial &&
    extraCurrent &&
    selectedTools.length &&
    Number.isInteger(calls) &&
    calls > 0 &&
    calls <= Math.min(10000, modelRead.resources.plan_max_calls);
  async function submit() {
    if (!ready || !modelRead || !connection || !canStart || !selectedMaterial) return;
    const workId = 'work-' + crypto.randomUUID();
    const data = {
      work_id: workId,
      title: editedGoal.title,
      goal: editedGoal.goal,
      member_name: responsible?.name ?? member,
      member_id: responsible?.member_id ?? 'member-' + crypto.randomUUID(),
      binding_id: responsible?.binding_id ?? 'binding-' + crypto.randomUUID(),
      mandate_id: 'mandate-' + crypto.randomUUID(),
      definition_id: responsible?.definition_id ?? 'definition-' + crypto.randomUUID(),
      ...(responsible ? {expected_binding_version: responsible.binding_version, expected_definition_version: responsible.definition_version} : {}),
      connection_id: connection.id,
      expected_revision: connection.revision,
      materials_root: selectedMaterial.id,
      material_version: selectedMaterial.version,
      ...(additional.length ? {additional_materials: additional.map(item => ({id: item.id, version: item.version}))} : {}),
      max_calls: calls,
      tools: [...selectedTools],
      ...(durableIntent ? { constraints: editedGoal.constraints, delivery_mode: deliveryMode } : {}),
      reason: durableIntent ? '用户批准这项工作的目标、责任、调用预算与交付方式' : '用户在核心任务页登记目标、责任与有限预算',
    };
    await command.send(data, modelRead.version, async (read) => {
      if (responsible && !read.ai_responsibilities?.some(item => item.binding_id === responsible.binding_id &&
          item.binding_version === responsible.binding_version && item.member_id === responsible.member_id &&
          item.definition_id === responsible.definition_id && item.definition_version === responsible.definition_version))
        throw new Error('负责成员或任职版本已变化，请刷新核对后提交');
      const freshMaterials = checkMaterials(await api.coreMaterials(scope.organizationId), scope);
      if (freshMaterials.version !== read.version || ![selectedMaterial, ...additional].every(chosen =>
          freshMaterials.materials.some(item => item.id === chosen.id && item.read_allowed && item.version === chosen.version && item.sha256 === chosen.sha256)))
        throw new Error('资料许可或版本已变化，请重新选择后提交');
      const fresh = await api.coreModels(scope.organizationId);
      const selected = fresh.connections.find((c) => c.id === connection.id);
      if (
        fresh.protocol !== 'core.models.v1' ||
        fresh.organization_id !== scope.organizationId ||
        fresh.access.principal_id !== scope.principalId
      )
        throw new WorkScopeLost();
      if (
        fresh.version !== read.version ||
        !fresh.access.can_configure ||
        fresh.governance_status !== 'active' ||
        !fresh.document_read_allowed ||
        !selected?.enabled ||
        !selected.is_default ||
        selected.revision !== connection.revision ||
        calls > fresh.resources.plan_max_calls
      ) {
        throw new Error('配置或版本已变化，请刷新核对后提交');
      }
    }, durableIntent ? markSubmitted : undefined);
  }
  return (
    <section aria-label={durableIntent ? '开始 AI 工作' : '登记 AI 工作'}>
      {command.reference ? (
        <>
          {durableIntent ? <>
            <p>{command.reference.resolved ? (command.reference.outcome === 'succeeded' ? '工作意图已持久接受，进度见原工作。' : '开始工作的请求已被拒绝。') : '开始工作的原请求已保留，请查询原回执。'}</p>
            <details><summary>开始工作请求记录</summary><p>{command.reference.id}</p></details>
          </> : <p>
              {command.reference.resolved ? '登记已记录' : '登记原请求已保留；请查询，不要重复登记'} ·{' '}
              {command.reference.id}
            </p>}
          <button type="button" disabled={command.checking} onClick={() => void command.lookup()}>
            {durableIntent ? '查询开始工作的原请求' : '查询登记原请求'}
          </button>
          {canStart && command.reference.resolved && (
            <button
              type="button"
              disabled={command.sending || command.checking}
              onClick={() => {
                command.another();
                if (!durableIntent || command.reference?.outcome === 'succeeded') {
                  if (!durableIntent) clearGoal();
                  setMaterials(null);
                  setAdditional([]);
                  setBindingId(undefined);
                }
                void models.refetch();
              }}
            >
              {durableIntent ? (command.reference.outcome === 'succeeded' ? '提出另一项工作' : '返回工作目标') : '登记另一项工作'}
            </button>
          )}
        </>
      ) : (
        (canStart || durableIntent) && (
          <details className="start-work">
            <summary>{durableIntent ? '提出工作目标' : '登记新的 AI 工作'}</summary>
            {durableIntent ? <>
              <p>批准后，工作按所选资料、模型版本、工具和调用上限推进。目标与约束只用于执行这项工作。</p>
              {!canStart && <p>当前无法开始工作。请核对治理授权和已采用的默认模型连接。可在本页保留目标。</p>}
              {matches && connection && (!modelRead.document_read_allowed || modelRead.governance_status !== 'active' || !modelRead.access.can_configure) &&
                <p>当前治理或资料工具授权不足，请到“能力与资源”核对。</p>}
            </> : <p>保存目标、责任成员和调用预算；登记不调用模型，保存后可另行准备并运行。</p>}
            {matches && connection ? (
              <p>
                采用连接：{connection.name} · {connection.model}{durableIntent && ` · 版本 ${connection.revision}`}
              </p>
            ) : (
              <p>尚无可用的已采用连接，请先到“模型与 API”页核对。</p>
            )}
            <label>
              工作标题
              <input maxLength={200} value={editedGoal.title} onChange={(e) => updateGoal({title: e.target.value})} />
            </label>
            <label>
              目标
              <textarea maxLength={100000} value={editedGoal.goal} onChange={(e) => updateGoal({goal: e.target.value})} />
            </label>
            {durableIntent && <label>
              约束（选填）
              <textarea maxLength={4096} value={editedGoal.constraints} onChange={(e) => updateGoal({constraints: e.target.value})} />
            </label>}
            {!!available.length && <label>负责 AI 成员
              <select value={selectedBindingId} onChange={event => setBindingId(event.target.value)}>
                {available.map(item => <option key={item.binding_id} value={item.binding_id}>{item.name}</option>)}
                <option value="">新建 AI 成员</option>
              </select>
            </label>}
            {!selectedBindingId && <label>
              负责 AI 成员名称
              <input maxLength={200} value={member} onChange={(e) => setMember(e.target.value)} />
            </label>}
            <MaterialPicker scope={scope} value={materials} onChange={item => {
              setMaterials(item);
              setAdditional(values => values.filter(value => value.id !== item?.id));
            }} />
            {!!selectedMaterial && !!(extraOptions.length || additional.length) && <fieldset>
              <legend>其他已授权业务资料</legend>
              {extraOptions.map(item => <label key={item.id}>
                <input type="checkbox" checked={additional.some(value => value.id === item.id && value.version === item.version)}
                  onChange={event => setAdditional(values => event.target.checked ? [...values.filter(value => value.id !== item.id), item] : values.filter(value => value.id !== item.id))} />
                {item.name}
              </label>)}
              {!extraCurrent && <button type="button" onClick={() => setAdditional([])}>清除已失效的资料选择</button>}
            </fieldset>}
            <label>
              调用上限
              <input
                type="number"
                min={1}
                max={10000}
                step={1}
                value={maxCalls}
                onChange={(e) => setMaxCalls(e.target.value)}
              />
            </label>
            <fieldset>
              <legend>允许的工具</legend>
              {['read_document', 'list_documents'].map((tool) => (
                <label key={tool}>
                  <input
                    type="checkbox"
                    checked={selectedTools.includes(tool)}
                    disabled={!!responsible}
                    onChange={() =>
                      setTools((list) =>
                        list.includes(tool) ? list.filter((t) => t !== tool) : [...list, tool],
                      )
                    }
                  />
                  {tool}
                </label>
              ))}
            </fieldset>
            {durableIntent && <>
              <label htmlFor={deliveryModeId}>交付方式</label>
              <select id={deliveryModeId} value={deliveryMode} onChange={e => updateGoal({deliveryMode: e.target.value === 'governor_review' ? 'governor_review' : 'automatic_text'})}>
                <option value="automatic_text">自动交付文本</option>
                <option value="governor_review">由治理者审查后交付</option>
              </select>
              <p>自动交付范围仅限这项工作的同组织文本成果。章程、组织目标、资源、任职、授权与退出事项仍按组织治理规则处理。</p>
            </>}
            <button
              type="button"
              disabled={!ready || command.sending || command.blocked || models.isFetching}
              onClick={() => void submit()}
            >
              {durableIntent ? '开始工作' : '登记 AI 工作'}
            </button>
            <button
              type="button"
              disabled={command.sending || models.isFetching}
              onClick={() => void models.refetch()}
            >
              {durableIntent ? '刷新模型配置' : '刷新登记配置'}
            </button>
          </details>
        )
      )}
      {command.note && <p role="status">{command.note}</p>}
    </section>
  );
}
