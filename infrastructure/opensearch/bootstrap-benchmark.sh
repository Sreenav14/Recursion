#!/bin/sh
set -eu

security_api() {
    curl --fail --silent --show-error --output /dev/null \
        --cacert /usr/share/opensearch/config/root-ca.pem \
        --user "admin:${OPENSEARCH_INITIAL_ADMIN_PASSWORD:?}" \
        --header 'Content-Type: application/json' \
        --request PUT --data-binary "$2" \
        "https://localhost:9200/_plugins/_security/api/$1"
}

cluster='"cluster:monitor/main", "indices:data/write/bulk"'
actions='"indices_all"'
case "${1:-benchmark}" in
    benchmark) role=recursion_benchmark; patterns='"ar-cand-smoke-*"' ;;
    campaign) role=recursion_campaign; patterns='"ar-cand-campaign-*"' ;;
    development-review) role=recursion_development_review; patterns='"ar-cand-development-*"' ;;
    knowledge) role=recursion_knowledge; patterns='"ar-knowledge-*", "ar-memory-*"' ;;
    research)
        workspace=$(printf '%s' "${2:?Supply workspace UUID}" | tr -d '-')
        project=$(printf '%s' "${3:?Supply project UUID}" | tr -d '-')
        printf '%s\n%s\n' "$workspace" "$project" | awk 'length != 32 || /[^0-9a-f]/ { exit 1 }'
        role=recursion_research
        patterns="\"ar-knowledge-$workspace-$project-*\""
        cluster='"cluster:monitor/main"'
        actions='"indices:data/read/search*"'
        ;;
    *) echo 'Expected benchmark, campaign, development-review, knowledge or research' >&2; exit 1 ;;
esac
security_api "roles/$role" "{
  \"cluster_permissions\": [$cluster],
  \"index_permissions\": [{\"index_patterns\": [$patterns], \"allowed_actions\": [$actions]}]
}"

# stdin is a JSON user document with the password and the matching role.
security_api "internalusers/$role" @-
