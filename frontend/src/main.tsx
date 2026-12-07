import React from "react"
import ReactDOM from "react-dom/client"
import { MutationCache, QueryClient, QueryClientProvider } from "@tanstack/react-query"
import App from "./App.tsx"
import "./index.css"
import { toast } from "sonner"

type ApiError = { response?: { data?: { error?: { message?: string } } } }

const queryClient = new QueryClient({
  mutationCache: new MutationCache({
    // aucune erreur de mutation ne reste silencieuse
    onError: (error, _variables, _onMutateResult, mutation) => {
      if (mutation.options.onError || mutation.options.meta?.handledLocally) return
      const message = (error as ApiError).response?.data?.error?.message
      toast.error(message ?? "Something went wrong. Please try again.")
    },
  }),
})

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </React.StrictMode>,
)
