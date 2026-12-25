# Founder Desk source

React + TypeScript + Tailwind v4 + shadcn/ui. Built into one self-contained file,
`dist/index.html`, which company-api serves unchanged at `/` and `/ui`. The image builds it; do not commit it.
A change in `public/` is also copied to `../app/static/`. `../app/static/desk.html` is an old build and unused.

```bash
npm ci
npm run dev     # http://localhost:5173, proxies the API to localhost:8765
npm run build   # writes dist/; CI compares it with the image's own build
```

Add components with `npx shadcn@latest add <name>`. Data contract: `src/lib/api.ts`
(`/desk/state` from `app/desk.py`; route scope `DESK` in `app/api_auth.py`).
