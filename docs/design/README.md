# Design reference

- `Autoresearch_UI_Design_Handoff.md` — design engineering handoff (iteration 4):
  tokens, routes, screen-by-screen feature contract, interaction rules.
- `Autoresearch_Interactive_Prototype.html` — the working client-side prototype
  the production UI in `apps/web/` is built from. Reference only; not a
  deployable app (handoff §7 step 1).

Production UI: `apps/web/` (React + TypeScript + Vite), bound to the real
FastAPI routes in `src/research/api/`.
