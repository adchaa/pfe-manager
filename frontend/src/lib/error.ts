import { isAxiosError } from "axios"

type ApiErrorBody = { error?: { message?: string }; message?: string } | string

export function extractErrorMessage(error: unknown): string {
  if (!error) return ""

  if (isAxiosError<ApiErrorBody>(error)) {
    const data = error.response?.data
    if (typeof data === "string") return data
    if (data?.error?.message) return data.error.message
    if (data?.message) return data.message
    return error.message || "An error occurred"
  }
  if (error instanceof Error) return error.message
  if (typeof error === "string") return error

  return "An unknown error occurred"
}
