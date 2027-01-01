import { afterAll, beforeAll, describe, expect, it } from "vitest"
import { AddressInfo } from "node:net"
import { Server } from "node:http"
import app from "../../src/app"
import { getFullSwaggerSpec } from "../../src/swagger/swagger"
import { swaggerManager } from "../../src/swagger/swagger.manager"
import errors from "../../src/util/errorsContants"

let server: Server
let baseUrl: string

beforeAll(async () => {
  server = app.listen(0)
  await new Promise<void>((resolve) => server.once("listening", resolve))
  const address = server.address() as AddressInfo
  baseUrl = `http://127.0.0.1:${address.port}`
})

afterAll(async () => {
  ;(server as any).closeAllConnections?.()
  await new Promise<void>((resolve, reject) => {
    server.close((error) => (error ? reject(error) : resolve()))
  })
})

describe("Application Express", () => {
  it("sert la documentation Swagger sur /api-docs/", async () => {
    const response = await fetch(`${baseUrl}/api-docs/`)

    expect(response.status).toBe(200)
    expect(response.headers.get("content-type")).toContain("text/html")
    const body = await response.text()
    expect(body).toContain("swagger-ui")
  })

  it("expose une spécification OpenAPI construite à partir des modules", () => {
    const spec = getFullSwaggerSpec() as any

    expect(spec.openapi).toMatch(/^3\./)
    expect(spec.info.title).toBeTypeOf("string")
    expect(spec.paths).toBeTypeOf("object")
    expect(Object.keys(spec.paths).length).toBeGreaterThan(0)
  })

  it("liste les modules Swagger enregistrés", () => {
    const modules = swaggerManager.listModules()

    expect(modules.length).toBeGreaterThan(0)
    expect(modules).toContain("Projects")
  })

  it("refuse une route protégée sans jeton", async () => {
    const response = await fetch(`${baseUrl}/api/reports`)

    expect(response.status).toBe(401)
    const body = (await response.json()) as any
    expect(body.error.code).toBe(errors.AUTH.TOKEN_REQUIRED.code)
  })

  it("refuse une route protégée avec un jeton invalide", async () => {
    const response = await fetch(`${baseUrl}/api/reports`, {
      headers: { Authorization: "Bearer not-a-jwt" },
    })

    expect(response.status).toBe(401)
    const body = (await response.json()) as any
    expect(body.error.code).toBe(errors.AUTH.INVALID_TOKEN.code)
  })
})
