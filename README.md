# React + TypeScript + Vite

This template provides a minimal setup to get React working in Vite with HMR and some ESLint rules.

Currently, two official plugins are available:

- [@vitejs/plugin-react](https://github.com/vitejs/vite-plugin-react/blob/main/packages/plugin-react) uses [Oxc](https://oxc.rs)
- [@vitejs/plugin-react-swc](https://github.com/vitejs/vite-plugin-react/blob/main/packages/plugin-react-swc) uses [SWC](https://swc.rs/)

## React Compiler

The React Compiler is not enabled on this template because of its impact on dev & build performances. To add it, see [this documentation](https://react.dev/learn/react-compiler/installation).

## Expanding the ESLint configuration

If you are developing a production application, we recommend updating the configuration to enable type-aware lint rules:

```js
export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      // Other configs...

      // Remove tseslint.configs.recommended and replace with this
      tseslint.configs.recommendedTypeChecked,
      // Alternatively, use this for stricter rules
      tseslint.configs.strictTypeChecked,
      // Optionally, add this for stylistic rules
      tseslint.configs.stylisticTypeChecked,

      // Other configs...
    ],
    languageOptions: {
      parserOptions: {
        project: ['./tsconfig.node.json', './tsconfig.app.json'],
        tsconfigRootDir: import.meta.dirname,
      },
      // other options...
    },
  },
])

```

You can also install [eslint-plugin-react-x](https://npmx.dev/package/eslint-plugin-react-x) and [eslint-plugin-react-dom](https://npmx.dev/package/eslint-plugin-react-dom) for React-specific lint rules:

```js
// eslint.config.js
import reactX from 'eslint-plugin-react-x'
import reactDom from 'eslint-plugin-react-dom'

export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      // Other configs...
      // Enable lint rules for React
      reactX.configs['recommended-typescript'],
      // Enable lint rules for React DOM
      reactDom.configs.recommended,
    ],
    languageOptions: {
      parserOptions: {
        project: ['./tsconfig.node.json', './tsconfig.app.json'],
        tsconfigRootDir: import.meta.dirname,
      },
      // other options...
    },
  },
])

```

## Run the app locally

The frontend sends chat messages to a Python JSON API. Start both processes
from the `WebSummarizer` folder, using two terminals:

```powershell
# Terminal 1: Python API at http://127.0.0.1:8000
python server.py
```

```powershell
# Terminal 2: Vite frontend at http://localhost:5173
npm run dev
```

Vite forwards requests under `/api` to the Python server, so the browser does
not need a separate CORS configuration. `POST /api/chat` accepts
`{"message":"..."}` and returns `{"reply":"..."}`. The endpoint currently
returns a confirmation to demonstrate the connection; replace the response
logic in `ApiHandler.do_POST` with your model call to generate real summaries.

## Google sign-in

Email and display names are both unique, compared without regard to case. A
Google account signs in using its verified email and profile name.

1. In Google Cloud Console, create an OAuth client ID for a **Web application**.
2. Add `http://localhost:5173` under **Authorized JavaScript origins**. Add the
   exact production frontend origin there as well.
3. Add the same client ID to the ignored `.env` file beside `server.py`:

   ```dotenv
   GOOGLE_CLIENT_ID=your-client-id
   VITE_GOOGLE_CLIENT_ID=your-client-id
   ```

4. For deployment, configure `GOOGLE_CLIENT_ID` on the Python backend and
   `VITE_GOOGLE_CLIENT_ID` in the frontend build environment, using the same ID.
   Restart both processes after changing the values.

The client ID is public; no client secret is used by this sign-in flow. Google
sign-in is shown only when `VITE_GOOGLE_CLIENT_ID` is configured. If a Google
profile name is already assigned to another email, sign-in is rejected to
preserve the one-name/one-email rule.
