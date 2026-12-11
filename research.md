## Step 1 integration finding

The previous Save path accepted a missing interpretation and created a default plan. Objective revisions could lose their interpretation while retaining workflow flags. The intake now stores a pending review in those cases. A receipt binds the reviewed objective, explicit settings, and clarification answers.

The project `.env` catalog DSN targets the original database. Its password was rejected when checked against the selected primary. The running supervisor supplied a working primary connection. The existing launcher generates and applies a new password on startup, so the running application was reused for verification.

## Fix 1 startup finding

The selected-primary adapter reused the original catalog role name from `.env` but generated and applied fresh passwords for that role and each worker login. Those passwords lived in child-process environments and were never saved for the next start. The verified primary credentials were recovered from their supervised processes and sealed in the Git-ignored Windows DPAPI file. The existing API and worker entry points now reside in the repository, and the supervisor authenticates and checks the scoped identities before launch.

## Fix 2 interpretation findings

The normal route excluded all local development planners. Its capability now checks the existing owner-scoped approval before enabling the local metered route. The grant binds the validated request and the runtime, and the existing exclusive consumption marker prevents a second dispatch.

A Luna response failed literal constraint validation. The existing interpreter now resolves whitespace, quotation marks, and equivalent Unicode punctuation back to exact spans of user text. Invented wording still fails validation. The normal browser request had a 30-second deadline while the model adapter allows 60 seconds. Objective preview now uses a 75-second browser deadline, with the existing default preserved for other requests.

## Fix 2 capability and consent

The capability response depended on an unused request grant written by an operator. Both objective screens received that same boolean, so they disabled interpretation after a grant expired or was consumed. The capability now reports whether the current workspace owner can authorize a metered preview. Confirming the dialog sends consent with the exact request to the existing endpoint. The gateway admits the authorized dispatch once and the existing exclusive consumption record prevents reusing an idempotency key after a restart.
