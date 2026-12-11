"""Public synthetic cases packaged separately from durable development workers."""

COMPUTATION_SEED = 41

INVENTORY_CONFIRMATION = (("blue", "blue", "missing", "red"), (), ("absent", "absent"), ("red", "blue"))
FLAGS_CONFIRMATION = (
    ((('{"Beta": true}', "Beta"), ('{"beta": true}', "Beta"), ('{"beta": true}', "beta")), (True, False, True)),
    ((('{"beta": 1}', "beta"), ('{"beta": 1}', "beta"), ("[]", "beta")), (False, False, False)),
)
FLAGS_INTEGRATION = (
    ((), (), 0),
    ((("invalid", "flag"), ("invalid", "flag")), (False, False), 1),
    ((('{"A": false}', "A"), ('{"a": true}', "a"), ('{"a": true}', "A")), (False, True, False), 2),
)
