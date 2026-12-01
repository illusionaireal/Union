import { useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api, errorText } from '../../api/client';
import { useWorkspace } from '../../app/workspace';
import { organizationPath } from '../../app/organization-routes';
import { CoreWorkRegistration } from './CoreWorkRegistration';
import { WorkRecovery } from './WorkRecovery';
import { WorkInputs } from './WorkInputs';
import { WorkIntentProgress } from './WorkIntentProgress';
import { WorkStream } from './WorkStream';
import { ResultList } from './ResultList';
import { accessLost, type WorkScope } from './useWorkCommand';
import { forgetInputDrafts } from './useWorkDraft';
import '../materials/materials.css';

function Preparation({ scope, workId }: { scope: WorkScope; workId?: string }) {
  const [lost, setLost] = useState(false);
  const [confirmedInputRead, setConfirmedInputRead] = useState(false);
  const read = useQuery({
    queryKey: ['core-work', scope.organizationId, scope.principalId, scope.serviceInstance],
    queryFn: ({ signal }) => api.coreWork(scope.organizationId, signal), retry: false,
    refetchInterval: query => query.state.data && !accessLost(query.state.error) ? 4000 : false,
  });
  const value = accessLost(read.error) ? undefined : read.data;
  const matches = value?.protocol === 'core.work.v1' && value.organization_id === scope.organizationId &&
    value.access.principal_id === scope.principalId;
  const works = matches ? value!.works.filter(work => !workId || work.id === workId) : [];
  const denied = lost || accessLost(read.error) || (value != null && !matches);
  useEffect(() => {
    if (denied) {
      forgetInputDrafts(scope.serviceInstance, scope.principalId, scope.organizationId);
      setConfirmedInputRead(false);
    } else if (matches && read.isSuccess && read.isFetchedAfterMount) setConfirmedInputRead(true);
  }, [denied, matches, read.isSuccess, read.isFetchedAfterMount, scope]);
  if (lost) return <p role="alert">工作读取权限已变化，请刷新组织后重开。</p>;
  return <section className="business-materials" aria-label="工作资料准备">
    <h1>{workId ? '工作详情' : '工作'}</h1>
    {read.isPending ? <p role="status">正在核对原工作与资料绑定…</p> : !matches || !value ?
      <p role="alert">工作暂不可读取；{errorText(read.error)}，请刷新核对当前身份。</p> : <>
      {read.error && <p role="status">暂时无法刷新工作。{errorText(read.error)}</p>}
      {!workId && <CoreWorkRegistration durableIntent scope={scope} canStart={value.access.can_start}
        responsibilities={value.ai_responsibilities} onAccessLost={() => setLost(true)} />}
      {!works.length && <p>{workId ? '指定工作不存在或不属于当前组织，未读取其他工作内容。' : '尚无工作。'}</p>}
      <ul className="material-list">{works.map(work => {
        const canManage = value.access.can_manage_results === true;
        const canAppend = value.access.can_append_input === true && ['pending', 'running', 'waiting'].includes(work.status) &&
          work.intent?.status !== 'stopped' && work.intent?.status !== 'delivered';
        return <li key={work.id}>
        <h2>{workId ? work.title : <Link to={`${organizationPath(scope.organizationId, 'work')}/${encodeURIComponent(work.id)}`}>{work.title}</Link>}</h2>
        <p>{work.goal}</p>
        <p>责任：{work.responsible.name} · 调用上限 {work.max_calls}</p>
        {work.intent ? <WorkIntentProgress scope={scope} work={work} intent={work.intent} version={value.version}
          canManage={canManage} onAccessLost={() => setLost(true)} /> : <>
          <p>执行状态：{work.status}</p>
          {!!work.results.length && <ResultList organizationId={scope.organizationId} works={[work]} />}
        </>}
        <p>{work.materials.available ? '资料绑定当前可读' : '资料许可或准备条件需核对'} · {work.materials.documents} 份</p>
        {work.tool_calls.filter(call => call.tool === 'read_document').map(call => <p key={call.step_ref}>
          实际读取依据：{String(call.arguments.path)} · {call.bytes} 字节 · SHA-256 {call.sha256} · 原工具回执 {call.step_ref}
        </p>)}
        {!work.tool_calls.some(call => call.tool === 'read_document') && <p>尚无实际资料读取依据；保存绑定不等于已读取。</p>}
        <WorkStream item={work} scope={{...scope, workId: work.id}} />
        {!work.intent && <WorkRecovery scope={scope} work={work} version={value.version} canManage={canManage} onAccessLost={() => setLost(true)} />}
        {confirmedInputRead ? <WorkInputs
          scope={scope} work={work} version={value.version} canAppend={canAppend}
          charterVersion={value.charter_version} policyVersion={value.policy_version}
          canRead={value.access.can_read_inputs === true} onAccessLost={()=>setLost(true)} /> :
          <p role="status">核对当前工作后可继续补充输入。</p>}
      </li>})}</ul>
    </>}
    <button className="button secondary" disabled={read.isFetching} onClick={() => void read.refetch()}>刷新工作资料依据</button>
    <Link className="button secondary" to={organizationPath(scope.organizationId, 'resources')}>返回能力与资源</Link>
  </section>;
}

export function WorkPanel({ workId }: { workId?: string }) {
  const { core, session } = useWorkspace();
  if (!core || !session?.principal_id || !session.service_instance) return null;
  const scope = {organizationId: core.au.id, principalId: session.principal_id, serviceInstance: session.service_instance};
  return <Preparation key={JSON.stringify([scope, workId])} scope={scope} workId={workId} />;
}
