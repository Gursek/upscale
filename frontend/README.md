# UpScale Frontend

The UpScale frontend is a SvelteKit static application for the point-of-sale,
inventory, invoicing, reporting, and administration interfaces.

## Local development

1. Copy `.env.example` to `.env`.
2. Set `VITE_API_BASE_URL` to the backend API URL. The local default is
   `http://localhost:5000/api`.
3. Install dependencies and start Vite:

   ```bash
   npm ci
   npm run dev
   ```

## Checks and production build

```bash
npm run check
npm run build
npm run preview
```

The production build is written to `build/`.

## Vercel

Set the Vercel project root directory to `frontend`. The settings in
`vercel.json` install dependencies, build the static application, and route SPA
navigation to `index.html`.

Set `VITE_API_BASE_URL` in Vercel to the deployed backend URL, including the
`/api` suffix. Do not add backend secrets to this frontend environment; Vite
embeds `VITE_*` values in browser code.
