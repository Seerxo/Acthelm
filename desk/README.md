# Founder Desk source

React + TypeScript + Tailwind v4 + shadcn/ui. Built into one self-contained file,
`../app/static/desk.html`, which company-api serves unchanged at `/` and `/ui`. The image
builds that file itself; the copy in git is an old build, so do not commit a new one.

```bash
npm ci
npm run dev     # http://localhost:5173, proxies the API to localhost:8765
npm run build   # rewrites ../app/static/desk.html (local use)
# After any change here record the new build; the image build stops, and CI fails, on any other (run in the repository root):
# sha256sum app/static/desk.html > desk/bundle.sha256
```

Add components with `npx shadcn@latest add <name>`. Data contract: `src/lib/api.ts`
(`/desk/state` from `app/desk.py`; route scope `DESK` in `app/api_auth.py`).
