# frontend

The React app. So far it is one page: a map of the listings, with the details of a listing in a side panel.

## Setup

Needs Node 22, and the database and the backend running (see the README files in the repository root and in `backend/`).

```
cd frontend
npm install        # download the packages listed in package.json
npm run dev        # start the page at http://localhost:5173, reloading as files change
npm run build      # check the types and produce the files for deployment in dist/
npm run lint       # look for mistakes
```

In development the page asks for `/api/...` and Vite passes those requests to the backend on port 8000 (see `vite.config.ts`).

## Layout

| File | What it is |
|---|---|
| `index.html` | The single HTML page. It only loads `src/main.tsx` |
| `src/main.tsx` | Starts React and puts `App` on the page |
| `src/App.tsx` | The top component: loads the data and decides what is shown |
| `src/ListingsMap.tsx` | The map: clusters, points, price labels, clicks |
| `src/ListingPanel.tsx` | The side panel with one listing's details |
| `src/GroupList.tsx` | The list shown when several listings share one spot |
| `src/api.ts` | The shapes of the backend's answers, and the functions that fetch them |
| `src/strings.ts` | Every piece of text on the page, in Hebrew and English. Change `LANG` there to switch the site's language and direction |
| `src/format.ts` | Turning values into text: prices, dates, labels |
| `src/index.css` | All the styling |
| `package.json` | The package list and the commands above |
| `vite.config.ts`, `tsconfig*.json`, `.oxlintrc.json` | Settings for Vite, TypeScript and the linter |
