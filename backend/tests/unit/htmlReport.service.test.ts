import { beforeEach, describe, expect, it, vi } from "vitest"
import {
  MeetingStatus,
  TaskStatus,
  TimelineEventType,
  ValidationStatus,
} from "../../src/models/enums"
import htmlReportService from "../../src/services/htmlReport.service"
import errors from "../../src/util/errorsContants"

const project = {
  _id: "project-1",
  title: "Projet",
  description: "Description",
  state: "ACTIVE",
}

const sprint = {
  _id: "sprint-1",
  title: "Sprint 1",
  status: "IN_PROGRESS",
  startDate: new Date("2026-01-01T00:00:00.000Z"),
  endDate: new Date("2026-01-14T00:00:00.000Z"),
  order: 1,
}

function task(overrides: Record<string, unknown> = {}) {
  return {
    _id: "task-1",
    title: "Tâche",
    userStoryId: "story-1",
    status: TaskStatus.TO_DO,
    estimatedHours: 2,
    validations: [],
    ...overrides,
  }
}

describe("HtmlReportService", () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it("refuse un identifiant utilisateur invalide avant toute requête", async () => {
    await expect(
      htmlReportService.generateSprintReport("invalid", "project-1", "sprint-1"),
    ).rejects.toMatchObject({
      statusCode: 400,
      code: errors.AUTH.INVALID_USER.code,
    })
  })

  it("refuse un projet auquel l'utilisateur n'a pas accès", async () => {
    vi.spyOn(htmlReportService, "isAuthorizedForProject").mockResolvedValue(
      null,
    )

    await expect(
      htmlReportService.generateSprintReport(
        "507f1f77bcf86cd799439011",
        "507f1f77bcf86cd799439012",
        "507f1f77bcf86cd799439013",
      ),
    ).rejects.toMatchObject({ statusCode: 403 })
  })

  it("calcule les statistiques d'un sprint et le taux de validation", async () => {
    const validations = [
      {
        status: ValidationStatus.VALIDATED,
        validatorId: { firstName: "Alice", lastName: "M", role: "ENCADRANT" },
        createdAt: new Date("2026-01-05T00:00:00.000Z"),
        meetingId: { title: "Réunion", plannedDate: new Date("2026-01-04") },
        note: "OK",
      },
    ]
    const userStories = [
      {
        _id: "story-1",
        title: "Story",
        description: "Desc",
        priority: 1,
        tasks: [
          task({
            _id: "task-1",
            status: TaskStatus.DONE,
            validations,
            assignedId: { _id: "user-1", firstName: "Bob", lastName: "D" },
          }),
          task({ _id: "task-2", status: TaskStatus.DONE }),
          task({ _id: "task-3", status: TaskStatus.IN_PROGRESS }),
          task({ _id: "task-4", status: TaskStatus.STANDBY }),
          task({ _id: "task-5", status: TaskStatus.TO_DO }),
        ],
      },
    ]

    const report = await (htmlReportService as any).buildSprintReportData(
      project,
      sprint,
      userStories,
      [],
    )

    expect(report.statistics).toMatchObject({
      totalTasks: 5,
      doneTasks: 2,
      inProgressTasks: 1,
      standbyTasks: 1,
      todoTasks: 1,
      progress: 40,
      validatedTasks: 1,
      pendingValidations: 1,
      validationRate: 50,
      userStoriesCount: 1,
    })
    expect(report.userStories[0].tasks[0]).toMatchObject({
      id: "task-1",
      assignedTo: { id: "user-1", firstName: "Bob", lastName: "D" },
    })
    expect(report.userStories[0].tasks[0].validations[0]).toMatchObject({
      status: ValidationStatus.VALIDATED,
      note: "OK",
    })
  })

  it("compte uniquement les tâches DONE sans validation comme en attente", () => {
    const pending = (htmlReportService as any).getPendingValidations([
      task({ _id: "done-pending", status: TaskStatus.DONE }),
      task({
        _id: "done-validated",
        status: TaskStatus.DONE,
        validations: [{ status: ValidationStatus.VALIDATED }],
      }),
      task({ _id: "todo", status: TaskStatus.TO_DO }),
    ])

    expect(pending).toEqual({
      total: 1,
      byTask: [
        {
          taskId: "done-pending",
          taskTitle: "Tâche",
          userStoryId: "story-1",
        },
      ],
    })
  })

  it("trie la chronologie du plus récent au plus ancien", async () => {
    const timeline = await (htmlReportService as any).buildTimeline(
      [
        {
          _id: "meeting-1",
          title: "Réunion",
          plannedDate: new Date("2026-01-01T00:00:00.000Z"),
          status: MeetingStatus.HELD,
          validatedAt: new Date("2026-01-01T00:00:00.000Z"),
        },
      ],
      [
        {
          createdAt: new Date("2026-01-03T00:00:00.000Z"),
          status: ValidationStatus.VALIDATED,
          validatorId: "user-1",
          taskId: "task-1",
          meetingId: "meeting-1",
          note: "OK",
        },
      ],
      [
        {
          createdAt: new Date("2026-01-02T00:00:00.000Z"),
          fromStatus: TaskStatus.TO_DO,
          toStatus: TaskStatus.DONE,
          taskId: "task-1",
          changedBy: "user-1",
          reason: "fini",
        },
      ],
      [
        {
          createdAt: new Date("2026-01-04T00:00:00.000Z"),
          versionNumber: 2,
          notes: "Version 2",
          fileUrl: "http://file",
          uploadedBy: "user-1",
        },
      ],
    )

    expect(timeline.map((event: any) => event.type)).toEqual([
      TimelineEventType.REPORT,
      TimelineEventType.VALIDATION,
      TimelineEventType.TASK,
      TimelineEventType.MEETING,
    ])
  })

  it("agrège les statistiques globales du projet", async () => {
    const allTasks = [
      task({
        _id: "task-1",
        status: TaskStatus.DONE,
        estimatedHours: 4,
        validations: [{ status: ValidationStatus.VALIDATED }],
      }),
      task({
        _id: "task-2",
        status: TaskStatus.DONE,
        estimatedHours: 2,
        userStoryId: "story-2",
      }),
      task({
        _id: "task-3",
        status: TaskStatus.IN_PROGRESS,
        estimatedHours: 4,
        userStoryId: "story-2",
      }),
    ]
    const userStories = [
      { _id: "story-1", title: "Story 1", sprintId: "sprint-1", priority: 1 },
      { _id: "story-2", title: "Story 2", sprintId: "sprint-2", priority: 2 },
    ]
    const sprints = [
      sprint,
      {
        _id: "sprint-2",
        title: "Sprint 2",
        status: "PLANNED",
        startDate: new Date("2026-01-15T00:00:00.000Z"),
        endDate: new Date("2026-01-28T00:00:00.000Z"),
        order: 2,
      },
    ]

    const report = await (htmlReportService as any).buildGlobalReportData(
      {
        ...project,
        student: { _id: "user-1", firstName: "Bob", lastName: "D" },
        academicSupervisor: null,
        companySupervisor: null,
      },
      sprints,
      userStories,
      [
        {
          _id: "meeting-1",
          title: "Réunion",
          plannedDate: new Date("2026-01-01"),
          status: MeetingStatus.HELD,
          refs: [],
        },
      ],
      allTasks,
      [
        {
          versionNumber: 1,
          fileUrl: "http://file",
          notes: "Rapport",
          createdAt: new Date("2026-01-02"),
        },
      ],
      [],
      {
        total: 1,
        byTask: [{ taskId: "task-2", taskTitle: "Tâche" }],
      },
    )

    expect(report.statistics.global).toMatchObject({
      totalTasks: 3,
      doneTasks: 2,
      inProgressTasks: 1,
      standbyTasks: 0,
      todoTasks: 0,
      progress: 67,
      validatedTasks: 1,
      pendingValidations: 1,
      validationProgress: 50,
      sprintsCount: 2,
      userStoriesCount: 2,
      meetingsCount: 1,
      reportVersionsCount: 1,
      totalEstimatedHours: 10,
      completedHours: 6,
    })
    expect(report.statistics.byStatus).toEqual({
      done: 2,
      inProgress: 1,
      standby: 0,
      todo: 0,
    })
    expect(report.sprints[0].statistics.totalTasks).toBe(1)
    expect(report.sprints[1].statistics.totalTasks).toBe(2)
    expect(report.userStories[1].statistics.progress).toBe(50)
    expect(report.dashboard.latestMeetings).toHaveLength(1)
    expect(report.dashboard.latestReports).toHaveLength(1)
  })
})
