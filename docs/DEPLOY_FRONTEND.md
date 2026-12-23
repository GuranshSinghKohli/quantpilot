# Deploy the frontend alone on Vercel

The Next.js App Router prerenders `/`, `/lab` and `/research` at build time.
No FastAPI service, database, worker or API key is required. This is a normal
Next.js deployment, not a static export of every route in the repository.

## Import

1. In [Vercel New Project](https://vercel.com/new), choose **Import Git Repository**
   and import [GuranshSinghKohli/quantpilot](https://github.com/GuranshSinghKohli/quantpilot).
2. Set **Root Directory** to `frontend` and **Framework Preset** to **Next.js**.
3. Leave **Build and Output Settings** at the project defaults. The existing
   `frontend/vercel.json` specifies `npm install` and `npm run build` (`next build`).
   Keep **Output Directory** automatic (`.next`), not `public` or `out`.
4. **Environment Variables:** none required. For both Preview and Production,
   leave `NEXT_PUBLIC_API_URL` and `NEXT_PUBLIC_LAB_SOURCE` unset. Leave
   `LAB_SOURCE` unset (defaults to `static`) or set it to `static`. Remove any
   inherited API URL if reusing a project configured for a backend.
5. Click **Deploy**. Changes to these variables require a new build.

## Verify the static build

To reproduce locally from the repository root with the same variables unset:

```sh
cd frontend
npm ci
npm run build
npm start
```

Check the build summary for `○` (Static) on all three routes. Open each route
directly on the deployment or at `http://localhost:3000`:

- `/` and `/lab` show the committed snapshot from `public/data/lab/eval-v3.json`.
  Next.js reads it from disk during the build; no API request is needed.
- `/research` starts offline, with **Run research** disabled and a link to the
  Eval Lab. With no API URL it makes no health check, even after hydration.

## Optional local live mode

With FastAPI running on port 8000, run this from `frontend`:

```sh
LAB_SOURCE=api NEXT_PUBLIC_API_URL=http://127.0.0.1:8000 npm run dev
```

`/` stays static. `/lab` fetches the live snapshot in the browser and falls
back to the committed snapshot with a notice on failure. `LAB_SOURCE` takes
precedence over the existing `NEXT_PUBLIC_LAB_SOURCE=api` option. For live
research alone, set only `NEXT_PUBLIC_API_URL`. `next dev` also supports the
localhost API default, which production builds do not use. Never put secrets
in `NEXT_PUBLIC_*` variables; they are included in the browser bundle.
