"""Record staging before transport and inventory expired, unregistered assets."""

from re import fullmatch
from uuid import uuid4


class StagedAssets:
    def __init__(self, transaction, scope):
        self._transaction = transaction
        self._scope = (scope.workspace_id, scope.project_id)

    def _owns_key(self, bucket, key):
        workspace, project = self._scope
        if bucket == "opensearch":
            prefix = f"{workspace.hex}-{project.hex}-"
            return fullmatch(rf"ar-cand-(?:campaign|development)-{prefix}[0-9a-f]{{32}}", key) is not None
        if bucket in ("ar-sources", "ar-benchmarks"):
            identity = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
            digest = r"[0-9a-f]{64}"
            if bucket == "ar-sources":
                return fullmatch(rf"research-features/{workspace}/{project}/{identity}/{identity}/{digest}", key) is not None
            if key.startswith("research-development-cases/"):
                return fullmatch(rf"research-development-cases/{workspace}/{project}/{identity}/{digest}", key) is not None
        prefixes = {
            "ar-artifacts": f"{workspace}/{project}/", "ar-reports": f"{workspace}/{project}/",
            "ar-holdout-queries": f"{workspace}/{project}/",
            "ar-final-evidence": f"w/{workspace}/p/{project}/final/",
            "ar-benchmarks": f"private/{workspace}/{project}/",
        }
        return bucket in prefixes and key.startswith(prefixes[bucket])

    def begin(self, bucket, key):
        if not self._owns_key(bucket, key):
            raise ValueError("The asset key does not belong to the staging scope.")
        with self._transaction() as cursor:
            cursor.execute("""
                INSERT INTO ar.staged_assets AS assets
                    (workspace_id, project_id, bucket, object_key, expires_at, state)
                VALUES (%s, %s, %s, %s, clock_timestamp() + interval '2 hours', 'staging')
                ON CONFLICT (workspace_id, project_id, bucket, object_key)
                DO UPDATE SET expires_at = excluded.expires_at,
                    state = CASE WHEN assets.state = 'removed' THEN 'staging' ELSE assets.state END
                WHERE assets.state IN ('staging', 'registered', 'removed') RETURNING state
            """, (*self._scope, bucket, key))
            if cursor.fetchone() is None:
                raise ValueError("The asset key is being cleaned up.")

    def written(self, bucket, key, version):
        with self._transaction() as cursor:
            cursor.execute("""
                UPDATE ar.staged_assets SET object_version = %s
                WHERE (workspace_id, project_id, bucket, object_key) = (%s, %s, %s, %s)
                    AND state IN ('staging', 'registered')
                    AND (object_version IS NULL OR object_version = %s)
            """, (version, *self._scope, bucket, key, version))
            if cursor.rowcount != 1:
                raise ValueError("The staged asset version changed.")

    def registered(self, cursor, bucket, key, version):
        cursor.execute("""
            UPDATE ar.staged_assets SET state = 'registered', object_version = %s
            WHERE (workspace_id, project_id, bucket, object_key) = (%s, %s, %s, %s)
                AND state IN ('staging', 'registered') AND (object_version IS NULL OR object_version = %s)
        """, (version, *self._scope, bucket, key, version))
        if cursor.rowcount != 1:
            raise ValueError("The staged asset is unavailable for registration.")

    def temporary_index(self, name, event):
        if event == "opening":
            self.begin("opensearch", name)
        else:
            with self._transaction() as cursor:
                cursor.execute("""
                    UPDATE ar.staged_assets SET state = 'removed'
                    WHERE (workspace_id, project_id, bucket, object_key) = (%s, %s, 'opensearch', %s)
                        AND state = 'staging'
                """, (*self._scope, name))

    def inventory(self, limit=100):
        """Dry-run only. Unknown exact versions require reconciliation."""
        if not 1 <= limit <= 1000:
            raise ValueError("Set a staging inventory limit from 1 to 1000.")
        with self._transaction() as cursor:
            cursor.execute("""
                SELECT s.bucket, s.object_key, s.object_version, s.expires_at
                FROM ar.staged_assets s
                WHERE (s.workspace_id, s.project_id) = (%s, %s)
                    AND s.state IN ('staging', 'deleting') AND s.expires_at <= clock_timestamp()
                    AND NOT ar.staged_asset_referenced(s.workspace_id, s.project_id, s.bucket, s.object_key)
                ORDER BY s.expires_at, s.bucket, s.object_key LIMIT %s
            """, (*self._scope, limit))
            return [{"bucket": bucket, "key": key, "version": version, "expired_at": expiry.isoformat(),
                     "status": "unknown_version" if version is None and bucket != "opensearch" else "review"}
                    for bucket, key, version, expiry in cursor.fetchall()]

    def cleanup(self, remove, limit=100):
        results = []
        for row in self.inventory(limit):
            bucket, key, version = row["bucket"], row["key"], row["version"]
            if not self._owns_key(bucket, key) or (bucket != "opensearch" and not version):
                continue
            token = uuid4()
            identity = (*self._scope, bucket, key)
            with self._transaction() as cursor:
                cursor.execute("""
                    UPDATE ar.staged_assets s SET state = 'deleting', cleanup_token = %s,
                        expires_at = clock_timestamp() + interval '10 minutes'
                    WHERE (s.workspace_id, s.project_id, s.bucket, s.object_key) = (%s, %s, %s, %s)
                        AND s.state IN ('staging', 'deleting') AND s.expires_at <= clock_timestamp()
                        AND s.object_version IS NOT DISTINCT FROM %s
                        AND NOT ar.staged_asset_referenced(s.workspace_id, s.project_id, s.bucket, s.object_key)
                    RETURNING cleanup_token
                """, (token, *identity, version))
                if cursor.fetchone() != (token,):
                    continue
            remove(bucket, key, version)
            with self._transaction() as cursor:
                cursor.execute("""
                    UPDATE ar.staged_assets SET state = 'removed', cleanup_token = NULL, object_version = NULL
                    WHERE (workspace_id, project_id, bucket, object_key) = (%s, %s, %s, %s)
                        AND state = 'deleting' AND cleanup_token = %s
                """, (*identity, token))
                if cursor.rowcount == 1:
                    results.append({**row, "status": "removed"})
        return results
