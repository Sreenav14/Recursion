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

case "${1:-benchmark}" in
    benchmark) role=recursion_benchmark; patterns='"ar-cand-smoke-*"' ;;
    campaign) role=recursion_campaign; patterns='"ar-cand-campaign-*"' ;;
    development-review) role=recursion_development_review; patterns='"ar-cand-development-*"' ;;
    knowledge) role=recursion_knowledge; patterns='"ar-knowledge-*", "ar-memory-*"' ;;
    *) echo 'Expected benchmark, campaign, development-review or knowledge' >&2; exit 1 ;;
esac
security_api "roles/$role" "{
  \"cluster_permissions\": [\"cluster:monitor/main\", \"indices:data/write/bulk\"],
  \"index_permissions\": [{\"index_patterns\": [$patterns], \"allowed_actions\": [\"indices_all\"]}]
}"

# stdin is a JSON user document with the password and the matching role.
security_api "internalusers/$role" @-
