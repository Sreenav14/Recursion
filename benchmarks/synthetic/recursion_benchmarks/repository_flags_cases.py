"""Public development cases for the first-party feature-flag fixture."""

DEVELOPMENT = (
    ((('{"New": true}', "New"), ('{"new": true}', "new"), ('{"New": true}', "new")), (True, True, False)),
    ((("null", "x"), ("broken", "x"), ("null", "x")), (False, False, False)),
)
