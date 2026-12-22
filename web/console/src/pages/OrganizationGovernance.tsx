import type { GovernedAURead } from '../api/types';
import { Card } from '../components/ui';
import { GovernanceButton } from '../features/governance/GovernanceProvider';
import { AppointmentCard, MandateCard } from '../features/governance/ResponsibilityWorkspace';

const matterNames: Record<string, string> = {
  charter: '章程',
  goal: '目标',
  resources: '资源',
  appointments: '任职',
  mandates: '授权',
  dissolution: '解散',
};
export const governanceStatus = { prepared: '治理准备中', active: '本地治理有效', unavailable: '治理当前不可用', exited: '治理已退出' };

/** The current governance projection; no Work execution or route dispatch. */
export function OrganizationGovernance({ read }: { read: GovernedAURead }) {
  const { au } = read;
  const { governance } = au;
  const { unavailability, nomination, recovery_ack: recoveryAck } = governance;
  const successor = unavailability.successor_principal_id;
  const successorConfirmed = recoveryAck?.principal_id === successor
    && recoveryAck?.policy_version === au.policy_version;
  const runtime = au.work_runtime;
  const bindings = Object.values(runtime?.bindings ?? {}).filter(binding => binding.active && !au.bindings[binding.id]);
  const works = Object.values(runtime?.works ?? {}).filter(work => ['pending', 'running', 'waiting'].includes(work.status));
  return <>
    <Card title="组织目的" action={<GovernanceButton kind="set_goal" />}>
      <p className="au-text">{au.goal}</p>
      <p>内部文字记录：{read.capabilities.local_submission ? '已启用' : '未启用'}</p>
    </Card>
    {read.readiness_gaps.length > 0 && <div className="connection-warning" role="status">
      <p>当前治理读取报告的缺口：</p><ul>{read.readiness_gaps.map(gap => <li key={gap}>{gap}</li>)}</ul>
    </div>}
    <Card title="当前治理">
      <p>{governanceStatus[read.governance_status]} · 政策版本 {au.policy_version}</p>
      <p>当前治理权来自有效规则。初始主体是创建历史，账号或宿主访问不会替代当前授权。</p>
      <p>有效期限：{governance.valid_until === null ? '尚未启用' : new Date(governance.valid_until * 1000).toLocaleString('zh-CN')}</p>
      <details><summary>治理主体与程序</summary><dl className="au-facts">
        <div><dt>当前治理主体</dt><dd>{governance.current_principal_id}</dd></div>
        <div><dt>最终决定方</dt><dd>{governance.final_decision_principal_id}</dd></div>
        <div><dt>初始治理主体</dt><dd>{au.governance_root.governor_principal_id}</dd></div>
        <div><dt>保留事项</dt><dd>{governance.reserved_matters.map(matter => matterNames[matter] ?? matter).join('、')}</dd></div>
        <div>
          <dt>失能处理</dt>
          <dd>
            {unavailability.mode === 'exit_after_timeout' ? '到期后退出' : '到期后由已确认后继者接任'}
            {' · '}{unavailability.timeout_seconds} 秒
          </dd>
        </div>
        {successor && <>
          <div><dt>指定后继者</dt><dd>{successor}</dd></div>
          <div><dt>恢复职责</dt><dd>{successorConfirmed ? `已确认政策 v${au.policy_version}` : '待后继者确认当前政策'}</dd></div>
        </>}
        {nomination && <div>
          <dt>待确认提名</dt>
          <dd><p>{nomination.principal_id} · 政策 v{nomination.policy_version}</p><p>{nomination.reason}</p></dd>
        </div>}
      </dl></details>
      <div className="governance-actions"><GovernanceButton kind="activate_governance" primary /><GovernanceButton kind="renew_governance" /><GovernanceButton kind="acknowledge_recovery" /><GovernanceButton kind="accept_governance" /><GovernanceButton kind="recover_governance" /><GovernanceButton kind="configure_governance" /><GovernanceButton kind="nominate_governor" /><GovernanceButton kind="exit_governance" /></div>
    </Card>
    <Card title={`当前章程 · v${au.charter_version}`} action={<GovernanceButton kind="amend_charter" />}><p className="au-text">{au.charter.text}</p><p>{au.charter.board_can_amend ? '修订须按当前规则采用，预览与保存输入不会自动生效。' : '现行章程关闭修订和治理程序调整。'}</p></Card>
    <AppointmentCard au={au} />
    <MandateCard au={au} />
    <Card title="成员与责任">
      <p>当前有 {Object.values(au.bindings).filter(item => item.active).length} 项有效人工职责与 {bindings.length} 项有效 AI 任职。</p>
      {works.length > 0 && <ul className="governance-records">{works.map(work => {
        const binding = runtime?.bindings[work.responsible_binding_id];
        const mandate = runtime?.mandates[work.mandate_id];
        return <li key={work.id}>
          <h3>{work.title}</h3>
          <p>责任成员：{binding && (runtime?.members[binding.member_id]?.name ?? binding.member_id)} · {mandate?.active ? '授权有效' : '授权已撤销'}</p>
          <div className="governance-actions">
            {binding?.active && !au.bindings[binding.id] && bindings.some(other => other.id !== binding.id) &&
              <GovernanceButton kind="handoff_responsibility" defaults={{from_binding_id: binding.id}}>交接 AI 工作</GovernanceButton>}
            {mandate?.active && !au.mandates[mandate.id] &&
              <GovernanceButton kind="revoke_mandate" defaults={{mandate_id: mandate.id}} />}
          </div>
        </li>;
      })}</ul>}
    </Card>
  </>;
}
