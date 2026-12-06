import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest"
import express, { NextFunction, Request, Response } from "express"
import { AddressInfo } from "node:net"
import { Server } from "node:http"
import reportRoutes from "../../src/routers/report.routes"
import reportService from "../../src/services/report.service"
import { UserRole } from "../../src/models/enums"

function createApp() {
  const app = express()
  app.use(express.json())
  app.use((req, _res, next) => {
    const role = req.header("x-test-role")
    if (role && role !== "none") {
      ;(req as any).user = {
        id: "user-1",
        email: "user@example.test",
        role,
      }
    }
    next()
  })
  app.use("/api/reports", reportRoutes)
  app.use((error: any, _req: Request, res: Response, _next: NextFunction) => {
    res.status(error.statusCode ?? 500).json({
      error: { code: error.code, message: error.message },
    })
  })
  return app
}

const app = createApp()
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

beforeEach(() => {
  vi.restoreAllMocks()
  vi.spyOn(reportService, "getAllReports").mockResolvedValue([
    { _id: "report-1" },
  ] as any)
  vi.spyOn(reportService, "getReportById").mockResolvedValue({
    _id: "report-42",
  } as any)
  vi.spyOn(reportService, "updateReport").mockImplementation(
    async (_userId, reportId, updatedData) =>
      ({ _id: reportId, ...updatedData }) as any,
  )
  vi.spyOn(reportService, "deleteReport").mockResolvedValue(true)
})

describe("Routes des rapports", () => {
  it("liste les rapports de l'utilisateur authentifié", async () => {
    const response = await fetch(`${baseUrl}/api/reports`, {
      headers: { "x-test-role": UserRole.ETUDIANT },
    })

    expect(response.status).toBe(200)
    await expect(response.json()).resolves.toEqual({
      success: true,
      data: [{ _id: "report-1" }],
    })
    expect(reportService.getAllReports).toHaveBeenCalledWith("user-1")
  })

  it("autorise les trois rôles sur la liste", async () => {
    for (const role of [
      UserRole.ETUDIANT,
      UserRole.ENCADRANT_UNIVERSITAIRE,
      UserRole.ENCADRANT_ENTREPRISE,
    ]) {
      const response = await fetch(`${baseUrl}/api/reports`, {
        headers: { "x-test-role": role },
      })
      expect(response.status).toBe(200)
    }
    expect(reportService.getAllReports).toHaveBeenCalledTimes(3)
  })

  it("refuse un rôle inconnu avec 403", async () => {
    const response = await fetch(`${baseUrl}/api/reports`, {
      headers: { "x-test-role": "ROLE_INCONNU" },
    })

    expect(response.status).toBe(403)
    expect(reportService.getAllReports).not.toHaveBeenCalled()
  })

  it("refuse une requête sans utilisateur avec 401", async () => {
    const response = await fetch(`${baseUrl}/api/reports`)

    expect(response.status).toBe(401)
    expect(reportService.getAllReports).not.toHaveBeenCalled()
  })

  it("lit un rapport par son identifiant", async () => {
    const response = await fetch(`${baseUrl}/api/reports/report-42`, {
      headers: { "x-test-role": UserRole.ETUDIANT },
    })

    expect(response.status).toBe(200)
    await expect(response.json()).resolves.toEqual({
      data: { _id: "report-42" },
    })
    expect(reportService.getReportById).toHaveBeenCalledWith(
      "user-1",
      "report-42",
    )
  })

  it("met à jour un rapport par son identifiant", async () => {
    const response = await fetch(`${baseUrl}/api/reports/report-42`, {
      method: "PATCH",
      headers: {
        "Content-Type": "application/json",
        "x-test-role": UserRole.ETUDIANT,
      },
      body: JSON.stringify({ notes: "mise à jour" }),
    })

    expect(response.status).toBe(200)
    await expect(response.json()).resolves.toEqual({
      data: { _id: "report-42", notes: "mise à jour" },
    })
    expect(reportService.updateReport).toHaveBeenCalledWith("user-1", "report-42", {
      notes: "mise à jour",
    })
  })

  it("supprime un rapport et renvoie 204", async () => {
    const response = await fetch(`${baseUrl}/api/reports/report-42`, {
      method: "DELETE",
      headers: { "x-test-role": UserRole.ETUDIANT },
    })

    expect(response.status).toBe(204)
    expect(reportService.deleteReport).toHaveBeenCalledWith(
      "user-1",
      "report-42",
    )
  })

  it("refuse un dépôt sans fichier avec 400", async () => {
    const response = await fetch(`${baseUrl}/api/reports`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-test-role": UserRole.ETUDIANT,
      },
      body: JSON.stringify({ notes: "sans fichier" }),
    })

    expect(response.status).toBe(400)
    const body = (await response.json()) as any
    expect(body.error.message).toContain("File is missing")
  })

  it("refuse un dépôt par un encadrant avec 403", async () => {
    const response = await fetch(`${baseUrl}/api/reports`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-test-role": UserRole.ENCADRANT_ENTREPRISE,
      },
      body: JSON.stringify({ notes: "interdit" }),
    })

    expect(response.status).toBe(403)
  })
})
