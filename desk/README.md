# Founder Desk source

React + TypeScript + Tailwind v4 + shadcn/ui. Built by `build.mjs` into the parts in
`../app/static/desk/`, which company-api serves as one self-contained page at `/` and `/ui`. Commit the built parts.
A name from a shared package that `src/` does not import yet must be added to the lists in `build.mjs`; the build stops until it is.

```bash
npm ci
npm run dev     # http://localhost:5173, proxies the API to localhost:8765
npm run build   # rewrites ../app/static/desk/; CI fails if it is stale
```

Add components with `npx shadcn@latest add <name>`. Data contract: `src/lib/api.ts`
(`/desk/state` from `app/desk.py`; route scope `DESK` in `app/api_auth.py`).
