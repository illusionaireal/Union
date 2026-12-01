# U-127 Work registration draft

For an unsubmitted durable Work on the normal Work page, retain the chosen delivery mode with the title, goal and constraints in the current browser tab. Restore it for the same service, principal and AU. Older drafts that omit the delivery mode retain their edits and show the existing automatic delivery default.

Reloading the form sends no command. An explicit submission uses the edited delivery mode. A definite rejection preserves the edits and allows the user to return to the form. An uncertain response still requires lookup of the original request. Only a matching successful receipt clears that submission's draft.

The narrow patch starts at PR #101 head `3a6787456b4c3264b2c8b8de0fc5e7d0ce159b64` and addresses #82 comment 511. The registration test first failed because the restored draft selected `automatic_text` instead of `governor_review`. The completed patch passed all 26 registration cases and `npm run check` (367 frontend cases). The production Chrome loopback passed 119 checks, including the reload, the captured request mode and explicit approval of the held candidate. It made zero real model calls.
