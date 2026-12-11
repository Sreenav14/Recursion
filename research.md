## Step 1 integration finding

The previous Save path accepted a missing interpretation and created a default plan. Objective revisions could lose their interpretation while retaining workflow flags. The intake now stores a pending review in those cases. A receipt binds the reviewed objective, explicit settings, and clarification answers.

The project `.env` catalog DSN targets the original database. Its password was rejected when checked against the selected primary. The running supervisor supplied a working primary connection. The existing launcher generates and applies a new password on startup, so the running application was reused for verification.

## Fix 1 startup finding

The selected-primary adapter reused the original catalog role name from `.env` but generated and applied fresh passwords for that role and each worker login. Those passwords lived in child-process environments and were never saved for the next start. The verified primary credentials were recovered from their supervised processes and sealed in the Git-ignored Windows DPAPI file. The existing API and worker entry points now reside in the repository, and the supervisor authenticates and checks the scoped identities before launch.
