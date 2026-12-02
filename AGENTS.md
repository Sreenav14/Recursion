# Recursion repository instructions

- Check with the user and get confirmation before introducing a new technology or changing an existing technology's status or default role.
- Read the [V1 plan](docs/architecture/Research_V1_Implementation_Plan.md), [feature contract](docs/architecture/Research_V1_Feature_and_Codebase_Specification.md) and [data architecture](docs/database/Research_V1_Complete_Data_Architecture.md). Track implementation decisions and validation in `planning.md`, `research.md` and `progress.md`.
- Keep process launchers in `workers/`, reusable code in the corresponding `src/research/` package, Alembic revisions in `migrations/`, and public test corpora in `benchmarks/`.
- Keep raw benchmark labels out of execution images and experimental indexes. Use separate evaluator inputs and scope search access to the relevant index family.
- Track the live M1 and M2 acceptance gates while M3 development proceeds. Use local Docker Compose and S3-compatible storage for this phase.
