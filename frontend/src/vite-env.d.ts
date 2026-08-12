/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_URL: string
  readonly VITE_WS_URL: string
  readonly VITE_AI_MODULE_URL: string
  readonly VITE_AI_MODULE_DEFAULT_CUSTOMER_ID: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
