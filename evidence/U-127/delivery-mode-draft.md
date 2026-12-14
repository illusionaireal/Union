# U-127 Work registration draft

For an unsubmitted durable Work on the normal Work page, retain the chosen delivery mode with the title, goal and constraints in the current browser tab. Restore it for the same service, principal and AU. Older drafts that omit the delivery mode retain their edits and show the existing automatic delivery default.

Reloading the form sends no command. An explicit submission uses the edited delivery mode. A definite rejection preserves the edits and allows the user to return to the form. An uncertain response still requires lookup of the original request. Only a matching successful receipt clears that submission's draft.

The narrow patch starts at PR #101 head `3a6787456b4c3264b2c8b8de0fc5e7d0ce159b64` and addresses #82 comment 511. The registration test first failed because the restored draft selected `automatic_text` instead of `governor_review`. The completed patch passed all 26 registration cases and `npm run check` (367 frontend cases). The production Chrome loopback passed 119 checks, including the reload, the captured request mode and explicit approval of the held candidate. It made zero real model calls.

## 2026-12-02 follow-up

HOME-GOOSE’s independent review in #82 comment 520 confirmed draft restoration, explicit submission, reset and old-draft compatibility. The existing direct HTTP 400 and 403 refusal cases now edit the original goal after returning to the form, verify one POST before resubmission and verify the new explicit request carries the changed goal, original constraints and `governor_review` under a new request ID.

The original #102 head `4085bad149a204adee79d474f01c1bacdb154905` reproduced the two published Python failures locally. Both precise registration assertions expected the entire responsible object without `binding_version`. The decision in #82 comment 519 keeps the response on `core.work.v1` and permits the optional integer field. The [Work read contract](../../specs/053-union-rewrite/s03-work-read-ui-contract.md) fixes its scope. The two complete-object assertions now include version 1 and retain the original member, duty, binding, definition, Mandate and no-dispatch checks. Runtime code is identical to `4085bad`. The browser component cases also verify that Work remains readable when the current binding version differs or is absent, with the old input draft hidden and zero Work commands sent.

| Command | Run window (UTC, 2026-12-01) | Result | Private log SHA-256 |
| --- | --- | --- | --- |
| `python -m unittest -v tests.test_core_work.CoreWorkTests.test_start_work_binds_ai_member_definition_binding_work_and_mandate_in_one_command tests.test_public_core_client.PublicWorkClientTests.test_public_work_registration_binds_responsibility_without_dispatch tests.test_core_work_http` | 17:40:33–17:40:38 | 3 passed | `45d266802e76aa4d85a28851f66ad75944840bc668b0aaddae20c8eae74e5590` |
| `npm run check` | 17:40:33–17:41:24 | 37 management, 359 Node and 369 Console tests passed | `44f51f0d4e51dbca58fa8fb87bd6a105a2097ffe46b7f36817f31a2dc8d20d50` |
| `npm exec --workspace @union/console -- vitest run src/features/work/registration.test.tsx --reporter=dot` | 17:42:10–17:42:26 | 26 passed | `c85bd405b67d6f27f51670c32d59fba54bfc0f769f1a65759eac48e920e5e954` |
| `node scripts/s02-models-browser.cjs` with `UNION_U121_BROWSER=1` | 17:42:10–17:42:49 | 119 Chrome checks passed, 13 loopback inference POSTs, zero real model calls | `43ab65823d1a04d99fa77e9563ea17cb117aef477bc37764bd50e54218ed8ef7` |

This is the combined draft and projection check against the third-batch candidate. Adoption requires the fresh PR checks, including Windows Python, and readback of the reviewer’s follow-up on the updated head. The first- and second-batch findings remain on #82.
