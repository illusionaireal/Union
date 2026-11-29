import { useCallback, useEffect, useState } from 'react';
import type { WorkScope } from './useWorkCommand';

const namespace = 'union-work-draft:';
const storageKey = (scope: WorkScope, slot: string[]) =>
  namespace + JSON.stringify([scope.serviceInstance, scope.principalId, scope.organizationId, ...slot]);

export function forgetInputDrafts(service?: string, principal?: string, organization?: string) {
  try {
    for (let index = sessionStorage.length - 1; index >= 0; index--) {
      const key = sessionStorage.key(index);
      if (!key?.startsWith(namespace)) continue;
      const [storedService, storedPrincipal, storedAU, slot] = JSON.parse(key.slice(namespace.length));
      if (slot === 'input' && (!service || service === storedService) && (!principal || principal === storedPrincipal) &&
          (!organization || organization === storedAU)) sessionStorage.removeItem(key);
    }
  } catch { /* Storage can be disabled. */ }
}

export function useWorkDraft<Fields extends Record<string, string>>(
  scope: WorkScope, slot: string[], initial: Fields, stamp: string | null = '', persist = true,
) {
  const key = storageKey(scope, slot);
  const [draft, setDraft] = useState(() => {
    let fields = initial;
    let submittedId: string | undefined;
    try {
      const stored = persist ? JSON.parse(sessionStorage.getItem(key) ?? 'null') : null;
      if (stamp !== null && stored?.stamp === stamp && stored.fields &&
          Object.keys(initial).every(field => typeof stored.fields[field] === 'string')) {
        fields = stored.fields;
        if (typeof stored.submittedId === 'string') submittedId = stored.submittedId;
      }
    } catch { /* Editing still works without browser storage. */ }
    return {key, stamp, fields, submittedId};
  });
  const current = draft.key === key && draft.stamp === stamp;
  if (!current) setDraft({key, stamp, fields: initial, submittedId: undefined});
  useEffect(() => {
    if (!current || !persist) return;
    try {
      if (stamp === null || !Object.values(draft.fields).some(Boolean)) sessionStorage.removeItem(key);
      else sessionStorage.setItem(key, JSON.stringify({stamp, fields: draft.fields, submittedId: draft.submittedId}));
    } catch { /* Retain the in-memory draft. */ }
  }, [current, draft, key, persist, stamp]);
  const update = (fields: Partial<Fields>) => setDraft(previous => ({...previous, fields: {...previous.fields, ...fields}, submittedId: undefined}));
  const markSubmitted = (submittedId: string) => setDraft(previous => ({...previous, submittedId}));
  const clear = useCallback((id?: string) => setDraft(previous => !id || previous.submittedId === id
    ? {...previous, fields: initial, submittedId: undefined} : previous), [initial]);
  return {fields: current ? draft.fields : initial, update, markSubmitted, clear};
}
