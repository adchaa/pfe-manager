import { beforeEach, describe, expect, it, vi } from "vitest"
import { Meeting } from "../../src/models/meeting"
import { Project } from "../../src/models/project"
import { ReportVersion } from "../../src/models/reportVersion"
import { Task } from "../../src/models/task"
import { UserStory } from "../../src/models/userStory"
import { User } from "../../src/models/user"
import { RefModel, UserRole } from "../../src/models/enums"
import meetingService from "../../src/services/meeting.service"
import errors from "../../src/util/errorsContants"

function query<T>(value: T) {
  const result: any = Promise.resolve(value)
  for (const method of ["populate", "select", "sort", "limit", "lean"]) {
    result[method] = vi.fn(() => result)
  }
  return result
}

function meetingData(overrides: Record<string, unknown> = {}) {
  return {
    projectId: "project-1",
    title: "Réunion de suivi",
    plannedDate: new Date("2026-01-10T10:00:00.000Z"),
    refs: [],
    ...overrides,
  }
}

describe("MeetingService", () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it("refuse une réunion sur un projet qui n'appartient pas à l'étudiant", async () => {
    vi.spyOn(Project, "findOne").mockResolvedValue(null)
    const create = vi.spyOn(Meeting, "create")

    await expect(
      meetingService.scheduleMeeting(meetingData() as any, "user-1"),
    ).rejects.toThrow("Project not found")
    expect(create).not.toHaveBeenCalled()
  })

  it("refuse une référence vers une user story inexistante", async () => {
    vi.spyOn(Project, "findOne").mockResolvedValue({ _id: "project-1" } as any)
    vi.spyOn(UserStory, "findById").mockResolvedValue(null)
    const create = vi.spyOn(Meeting, "create")

    await expect(
      meetingService.scheduleMeeting(
        meetingData({
          refs: [
            {
              referredToModel: RefModel.UserStory,
              referredToId: "story-1",
            },
          ],
        }) as any,
        "user-1",
      ),
    ).rejects.toThrow(errors.VALIDATION.USER_STORY_NOT_FOUND.message)
    expect(create).not.toHaveBeenCalled()
  })

  it("refuse une référence vers une tâche inexistante", async () => {
    vi.spyOn(Project, "findOne").mockResolvedValue({ _id: "project-1" } as any)
    vi.spyOn(Task, "findById").mockResolvedValue(null)

    await expect(
      meetingService.scheduleMeeting(
        meetingData({
          refs: [{ referredToModel: RefModel.Task, referredToId: "task-1" }],
        }) as any,
        "user-1",
      ),
    ).rejects.toThrow(errors.VALIDATION.TASK_NOT_FOUND.message)
  })

  it("refuse une référence vers un rapport inexistant", async () => {
    vi.spyOn(Project, "findOne").mockResolvedValue({ _id: "project-1" } as any)
    vi.spyOn(ReportVersion, "findById").mockResolvedValue(null)

    await expect(
      meetingService.scheduleMeeting(
        meetingData({
          refs: [
            {
              referredToModel: RefModel.ReportVersion,
              referredToId: "report-1",
            },
          ],
        }) as any,
        "user-1",
      ),
    ).rejects.toThrow(errors.VALIDATION.REPORT_NOT_FOUND.message)
  })

  it("planifie une réunion quand le projet et les références existent", async () => {
    vi.spyOn(Project, "findOne").mockResolvedValue({ _id: "project-1" } as any)
    vi.spyOn(UserStory, "findById").mockResolvedValue({
      _id: "story-1",
    } as any)
    vi.spyOn(Task, "findById").mockResolvedValue({ _id: "task-1" } as any)
    vi.spyOn(ReportVersion, "findById").mockResolvedValue({
      _id: "report-1",
    } as any)
    const created = { _id: "meeting-1" }
    vi.spyOn(Meeting, "create").mockResolvedValue(created as any)
    const data = meetingData({
      refs: [
        { referredToModel: RefModel.UserStory, referredToId: "story-1" },
        { referredToModel: RefModel.Task, referredToId: "task-1" },
        { referredToModel: RefModel.ReportVersion, referredToId: "report-1" },
      ],
    })

    await expect(
      meetingService.scheduleMeeting(data as any, "user-1"),
    ).resolves.toBe(created)
    expect(Meeting.create).toHaveBeenCalledWith({
      ...data,
      plannedBy: "user-1",
    })
  })

  it("renvoie une erreur quand la réunion demandée n'existe pas", async () => {
    vi.spyOn(Meeting, "findById").mockResolvedValue(null)

    await expect(
      meetingService.getMeetingById("meeting-1", "user-1"),
    ).rejects.toThrow(errors.VALIDATION.MEETING_NOT_FOUND.message)
  })

  it("renvoie une erreur quand l'utilisateur n'a pas planifié la réunion", async () => {
    vi.spyOn(Meeting, "findById").mockResolvedValue({
      plannedBy: { toString: () => "user-2" },
    } as any)

    await expect(
      meetingService.getMeetingById("meeting-1", "user-1"),
    ).rejects.toThrow(errors.AUTH.UNAUTHORIZED.message)
  })

  it("retourne la réunion à son auteur", async () => {
    const meeting = {
      _id: "meeting-1",
      plannedBy: { toString: () => "user-1" },
    }
    vi.spyOn(Meeting, "findById").mockResolvedValue(meeting as any)

    await expect(
      meetingService.getMeetingById("meeting-1", "user-1"),
    ).resolves.toBe(meeting)
  })

  it("retourne un tableau vide quand l'étudiant n'a pas de projet", async () => {
    vi.spyOn(User, "findById").mockResolvedValue({
      role: UserRole.ETUDIANT,
    } as any)
    vi.spyOn(Project, "findOne").mockReturnValue(query(null) as any)

    await expect(meetingService.getAllMeetings("user-1")).resolves.toEqual([])
  })

  it("liste les réunions des projets supervisés par un encadrant", async () => {
    vi.spyOn(User, "findById").mockResolvedValue({
      role: UserRole.ENCADRANT_UNIVERSITAIRE,
    } as any)
    vi.spyOn(Project, "find").mockReturnValue(
      query([{ _id: { toString: () => "project-1" } }]) as any,
    )
    const meeting = {
      _id: "meeting-1",
      toObject: () => ({ _id: "meeting-1" }),
    }
    vi.spyOn(Meeting, "find").mockReturnValue(query([meeting]) as any)

    await expect(meetingService.getAllMeetings("user-1")).resolves.toEqual([
      { _id: "meeting-1" },
    ])
  })

  it("valide une réunion quand l'encadrant dirige le projet", async () => {
    const meeting: any = {
      _id: "meeting-1",
      projectId: "project-1",
      save: vi.fn().mockResolvedValue(undefined),
    }
    vi.spyOn(Meeting, "findById").mockResolvedValue(meeting)
    vi.spyOn(Project, "findById").mockResolvedValue({
      academicSupervisor: { _id: { toString: () => "supervisor-1" } },
    } as any)

    await meetingService.validateMeetingBySupervisor("meeting-1", "supervisor-1")

    expect(meeting.validatedAt).toBeInstanceOf(Date)
    expect(meeting.save).toHaveBeenCalledOnce()
  })

  it("refuse la validation par un encadrant qui ne dirige pas le projet", async () => {
    vi.spyOn(Meeting, "findById").mockResolvedValue({
      _id: "meeting-1",
      projectId: "project-1",
    } as any)
    vi.spyOn(Project, "findById").mockResolvedValue({
      academicSupervisor: { _id: { toString: () => "supervisor-2" } },
    } as any)

    await expect(
      meetingService.validateMeetingBySupervisor("meeting-1", "supervisor-1"),
    ).rejects.toThrow(errors.AUTH.UNAUTHORIZED.message)
  })

  it("met à jour uniquement les champs autorisés par l'étudiant", async () => {
    const meeting: any = {
      _id: "meeting-1",
      plannedBy: { toString: () => "user-1" },
      title: "Ancien titre",
      status: "PLANNED",
      save: vi.fn().mockResolvedValue(undefined),
    }
    vi.spyOn(Meeting, "findById").mockResolvedValue(meeting)

    await meetingService.updateMeetingByStudent("meeting-1", "user-1", {
      title: "Nouveau titre",
      status: "HELD",
      projectId: "project-2",
    } as any)

    expect(meeting.title).toBe("Nouveau titre")
    expect(meeting.status).toBe("HELD")
    expect(meeting.projectId).toBeUndefined()
    expect(meeting.save).toHaveBeenCalledOnce()
  })
})
