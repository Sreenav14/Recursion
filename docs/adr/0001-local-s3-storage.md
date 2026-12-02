# ADR 0001 · Local S3-compatible object storage

**Status** · MinIO is the local object store. The application uses the S3 API.

Compose builds MinIO Community Edition from upstream `RELEASE.2025-10-15T17-29-55Z` and runs it on an internal network. PostgreSQL owns object identity, checksums and state. MinIO stores bytes and exact object versions. Keep the MinIO AGPL-3.0 notices and corresponding source available if distributing the image. [Upstream release](https://github.com/minio/minio/releases/tag/RELEASE.2025-10-15T17-29-55Z) · [License](https://github.com/minio/minio/blob/RELEASE.2025-10-15T17-29-55Z/LICENSE)

| Requirement | Design and verification |
| --- | --- |
| Private buckets | The signed initializer creates and verifies versioning on `ar-sources`, `ar-artifacts`, `ar-benchmarks`, `ar-reports` and `ar-final-evidence`. |
| Exact evidence versions | Record bucket, key, exact version ID, byte length, content type and SHA-256. Use conditional creation and validate content on version-specific reads. |
| Identity boundaries | The initializer uses a bootstrap identity. The private import tool uses its own scoped write and verification identity. Evaluator version reads use a separate policy. Compose publishes no host-facing MinIO ports. |
| API file access | The Compose API uses a dedicated identity with object writes and reads in `ar-sources`, `ar-artifacts` and `ar-reports`. It records exact object versions with checksums and verifies them on read. The local API metadata remains in process pending the PostgreSQL integration. |
| Private benchmark encryption | The importer requests SSE-S3 and verifies the encryption response on exact-version reads. Keep the local KMS key with the recovery material for the MinIO volume. [MinIO static KMS setup](https://github.com/minio/minio/blob/RELEASE.2025-10-15T17-29-55Z/docs/kms/IAM.md) |
| Existing volumes | The prior SeaweedFS data directory stays in its own volume. Moving existing data requires a checksum-verified manifest and remapping provider-assigned version IDs before switching consumers. An empty store can be replaced directly. |
| Future provider | Keep endpoint, credentials and region configurable. Revalidate access policy, exact versions, checksums and lifecycle behavior on any future destination. |

The V0 private import runs on the trusted operator path. Public and synthetic benchmark ingestion uses the browser catalog.
