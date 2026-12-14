# AU persistence adapters

- Follow the root AGENTS, ADR-0005/0006 and the active S01 contract.
- S05 extends the explicit contract in specs/053-union-rewrite/s05-contract.md.
  `governance_store.py` alone writes adopted V1 governance state, audit and
  receipts. The explicit first adoption snapshots schema 1 bytes, then moves
  that AU to schema 2 in one SQLite transaction; reads never migrate.
- Authorized initial rule/version refusals keep their original command receipt
  in schema 1 without adopting governance or rewriting creation facts.
- CoreAUStore validates original creation against its catalog intent separately
  from the current version/audit chain. Current authority lives in the AU;
  catalog creator remains the original creation-receipt owner only.
- `au_catalog.py` owns read-only validation of a catalog locator against the
  stored AU identity before Console/discovery callers construct a runtime.
  The catalog is a locator; the AU database owns its ID/profile.
- Reject incompatible or incomplete mappings; do not repair, create, migrate,
  register, dispatch or pause an AU from this resolver. Credentials and host
  paths must not appear in public diagnostics.
- The shared creation application uses `creation_catalog.py` as the only
  creation-intent/registration writer and chooses `legacy_au_store.py` or
  `core_au_store.py` by explicit profile. V1 has no Engine or board.key.
- New allocation validates the resolved directory before any filesystem write.
  Reopen/lifecycle validation matches the V1 adoption to the unique original
  intent, principal, AU ID, profile, charter, content and creation time.
- The AU database transaction holds state/root, initial charter and adoption.
  Catalog registration remains a separate transaction; unknown never rebuilds.
- Keep transactions explicit and handles closed. Do not claim an atomic
  transaction spanning catalog, AU databases and filesystem paths.
- S02 schema 3 is adopted only by an explicit model command. GovernanceStore
  remains the AU state/audit writer; `model_access_store.py` owns private
  request bodies, selected documents and tool receipts in that same AU
  transaction. No model credentials, implicit upgrades or duplicate facts.
- Preserve original creation payloads/receipts and unknown recovery. Required
  tests include catalog integrity, Console, HTTP, AU contract and mechanisms;
  run the full fixed-toolchain checks before delivery.
- S03 `documents.py` owns host-registered read-only roots
  (`<console-root>/document-roots.json`, written by the host operator only).
  HTTP carries the opaque reference; resolution rejects absolute, UNC, drive,
  NUL and traversal paths and any real path escaping the registered root,
  including directory links. Listing reports in-scope regular files; binary or
  oversized reads are refused with an explicit reason. This adapter never
  writes, creates or migrates, and AU work facts stay with the governance store.

- `work_context_store.py` owns private S03 model turns in the caller's existing
  GovernanceStore transaction. Step digests bind immutable payloads, original
  tool receipts and AU/Work/definition/binding/Mandate scope. Explicit successful
  turns create the optional table; reads never migrate or repair old history.
  Missing/tampered snapshots fail before redisclosure. No host paths, document
  bodies or native context enter public state. Verify `tests/test_work_context.py`.

- GovernanceStore checks pending automatic command identities as well as final
  receipts. Every command kind shares this exclusion; a new command cannot
  occupy the ID of a model call that has not yet returned. Internal dispatch
  events and final public receipts commit through this same writer, with their
  respective actual base versions; original public receipts stay immutable.

- S03 automatic dispatch/loop intent explicitly marks schema 4 in that same
  transaction. Schema 4 retains governance and private model validation; reads
  never migrate schema-3 history. Release selection checks durable dispatch
  semantics even for earlier schema-3 intents. Follow the dispatch compatibility
  contract and `tests/test_work_dispatch_compatibility.py`.

- U-092 `work_execution_store.py` saves complete original commands, private wire
  requests and immutable complete observations in the caller's GovernanceStore
  transaction. Bind the actual wire AU/request/model/grant/messages/tools to its
  frozen plan before reservation commit; its digest uses modeld's sorted compact
  JSON, not the command digest. Schema 5 is adopted only by explicit successful
  use; reads create no tables and migrate nothing. Revoked completed bodies remain
  private evidence with false action authority, never context/result/public output.
  Historical schemas 2/3/4 and original IDs/receipts/reservations remain supported.

- U-120 `material_store.py` owns bounded private business text in the caller's
  existing AU transaction; GovernanceStore owns its metadata/authorization,
  receipt and audit commit. Reads never create tables or grant permission.
  `documents.WorkDocuments` selects imported text only by explicit Work
  material versions and digests, with no host fallback. Authorized first reads
  return text; stored imported receipts keep only metadata. Private model
  contexts revalidate current scope and do not cross AI responsibility handoff.
  Follow `u120-business-materials-contract.md` and `test_business_materials`.

- U-093 `work_input_store.py` stores immutable AU/Work/input private UTF-8 bodies
  only in the caller's existing GovernanceStore transaction; scoped reads verify
  bytes/SHA and create nothing. The first successful append adopts schema 6;
  dispatch/loop/recovery preserve higher markers. Old installation candidates
  must reject actual input/body/snapshot features even under an incorrect lower
  marker. No real-data migration, dual writer or automatic read repair.
