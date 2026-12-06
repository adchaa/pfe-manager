import { beforeEach, describe, expect, it, vi } from "vitest"
import { Types } from "mongoose"
import { Task } from "../../src/models/task"
import { UserStory } from "../../src/models/userStory"
import { User } from "../../src/models/user"
import { TaskStatus } from "../../src/models/enums"
import taskService from "../../src/services/task.service"
import taskHistoryService from "../../src/services/taskHistory.service"
import errors from "../../src/util/errorsContants"

function query<T>(value: T) {
  const result: any = Promise.resolve(value)
  for (const method of ["populate", "select", "sort", "limit", "lean"]) {
    result[method] = vi.fn(() => result)
  }
  return result
}

describe("TaskService", () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it("autorise un utilisateur présent dans le projet de la tâche", async () => {
    const aggregate = vi
      .spyOn(Task, "aggregate")
      .mockResolvedValue([{ _id: "task-1" }] as any)
    const userId = "507f1f77bcf86cd799439011"
    const taskId = "507f1f77bcf86cd799439012"

    await expect(taskService.isAuthorizedForTask(userId, taskId)).resolves.toBe(
      true,
    )
    expect(aggregate).toHaveBeenCalledOnce()
    expect(aggregate.mock.calls[0][0]).toEqual([
      { $match: { _id: new Types.ObjectId(taskId) } },
      expect.objectContaining({ $lookup: expect.any(Object) }),
      { $unwind: "$userStory" },
      expect.objectContaining({ $lookup: expect.any(Object) }),
      { $unwind: "$sprint" },
      expect.objectContaining({ $lookup: expect.any(Object) }),
      { $unwind: "$project" },
      {
        $match: {
          $or: [
            { "project.student": new Types.ObjectId(userId) },
            { "project.companySupervisor": new Types.ObjectId(userId) },
            { "project.academicSupervisor": new Types.ObjectId(userId) },
          ],
        },
      },
      { $project: { _id: 1 } },
    ])
  })

  it("renvoie 404 quand la tâche demandée n'existe pas", async () => {
    vi.spyOn(Task, "findById").mockReturnValue(query(null) as any)

    await expect(
      taskService.getTaskById("user-1", "task-1"),
    ).rejects.toMatchObject({
      statusCode: 404,
      code: errors.TASK.NOT_FOUND.code,
    })
  })

  it("renvoie 403 quand l'utilisateur n'a pas accès à la tâche", async () => {
    vi.spyOn(Task, "findById").mockReturnValue(
      query({ _id: "task-1", title: "Tâche" }) as any,
    )
    vi.spyOn(taskService, "isAuthorizedForTask").mockResolvedValue(false)

    await expect(
      taskService.getTaskById("user-1", "task-1"),
    ).rejects.toMatchObject({ statusCode: 403 })
  })

  it("retourne la tâche quand l'utilisateur est autorisé", async () => {
    const task = { _id: "task-1", title: "Tâche" }
    vi.spyOn(Task, "findById").mockReturnValue(query(task) as any)
    vi.spyOn(taskService, "isAuthorizedForTask").mockResolvedValue(true)

    await expect(taskService.getTaskById("user-1", "task-1")).resolves.toBe(
      task,
    )
  })

  it("refuse la création d'une tâche sur une story non autorisée", async () => {
    vi.spyOn(taskService, "isAuthorizedForTaskCreation").mockResolvedValue(
      false,
    )
    const create = vi.spyOn(Task, "create")

    await expect(
      taskService.createTask("user-1", { title: "T", userStoryId: "story-1" }),
    ).rejects.toMatchObject({ statusCode: 403 })
    expect(create).not.toHaveBeenCalled()
  })

  it("refuse la création quand l'utilisateur assigné n'existe pas", async () => {
    vi.spyOn(taskService, "isAuthorizedForTaskCreation").mockResolvedValue(true)
    vi.spyOn(taskService, "userExists").mockResolvedValue(null)
    const create = vi.spyOn(Task, "create")

    await expect(
      taskService.createTask("user-1", {
        title: "T",
        userStoryId: "story-1",
        assignedId: "unknown",
      }),
    ).rejects.toMatchObject({ statusCode: 404 })
    expect(create).not.toHaveBeenCalled()
  })

  it("crée une tâche quand les contrôles passent", async () => {
    vi.spyOn(taskService, "isAuthorizedForTaskCreation").mockResolvedValue(true)
    vi.spyOn(taskService, "userExists").mockResolvedValue({ _id: "user-2" })
    vi.spyOn(Task, "create").mockResolvedValue({ _id: "task-1" } as any)
    const created = { _id: "task-1", title: "T" }
    vi.spyOn(Task, "findById").mockReturnValue(query(created) as any)

    await expect(
      taskService.createTask("user-1", {
        title: "T",
        description: "D",
        userStoryId: "story-1",
        estimatedHours: 4,
        assignedId: "user-2",
      }),
    ).resolves.toBe(created)
    expect(Task.create).toHaveBeenCalledWith({
      title: "T",
      description: "D",
      userStoryId: "story-1",
      estimatedHours: 4,
      assignedId: "user-2",
    })
  })

  it("interdit de modifier le statut via updateTask", async () => {
    vi.spyOn(Task, "findById").mockReturnValue(
      query({ _id: "task-1", status: TaskStatus.TO_DO }) as any,
    )
    vi.spyOn(taskService, "isAuthorizedForTask").mockResolvedValue(true)

    await expect(
      taskService.updateTask("user-1", "task-1", {
        status: TaskStatus.DONE,
      }),
    ).rejects.toMatchObject({
      statusCode: 400,
      code: errors.TASK.STATUS_CANNOT_BE_UPDATED.code,
    })
  })

  it("refuse de supprimer une tâche terminée", async () => {
    vi.spyOn(Task, "findById").mockReturnValue(
      query({ _id: "task-1", status: TaskStatus.DONE }) as any,
    )
    vi.spyOn(taskService, "isAuthorizedForTask").mockResolvedValue(true)
    const remove = vi.spyOn(Task, "findByIdAndDelete")

    await expect(
      taskService.deleteTask("user-1", "task-1"),
    ).rejects.toMatchObject({ statusCode: 400 })
    expect(remove).not.toHaveBeenCalled()
  })

  it("refuse un changement vers le statut déjà courant", async () => {
    vi.spyOn(Task, "findById").mockReturnValue(
      query({ _id: "task-1", status: TaskStatus.DONE }) as any,
    )
    vi.spyOn(taskService, "isAuthorizedForTask").mockResolvedValue(true)

    await expect(
      taskService.updateStatus("user-1", "task-1", TaskStatus.DONE),
    ).rejects.toMatchObject({
      statusCode: 400,
      code: errors.TASK.STATUS_ALREADY_SET.code,
    })
  })

  it("change le statut et journalise l'historique", async () => {
    const task: any = {
      _id: "task-1",
      status: TaskStatus.TO_DO,
      save: vi.fn().mockResolvedValue(undefined),
    }
    vi.spyOn(Task, "findById")
      .mockReturnValueOnce(query(task) as any)
      .mockReturnValueOnce(
        query({ _id: "task-1", status: TaskStatus.DONE }) as any,
      )
    vi.spyOn(taskService, "isAuthorizedForTask").mockResolvedValue(true)
    const history = vi
      .spyOn(taskHistoryService, "createHistory")
      .mockResolvedValue(undefined as any)

    await taskService.updateStatus(
      "user-1",
      "task-1",
      TaskStatus.DONE,
      "revue terminée",
    )

    expect(task.status).toBe(TaskStatus.DONE)
    expect(task.save).toHaveBeenCalledOnce()
    expect(history).toHaveBeenCalledWith(
      "task-1",
      TaskStatus.TO_DO,
      TaskStatus.DONE,
      "user-1",
      "revue terminée",
    )
  })

  it("détecte l'existence d'une user story et d'un utilisateur", async () => {
    vi.spyOn(UserStory, "exists").mockResolvedValue({ _id: "story-1" } as any)
    vi.spyOn(User, "exists").mockResolvedValue({ _id: "user-1" } as any)

    await expect(taskService.userStoryExists("story-1")).resolves.toEqual({
      _id: "story-1",
    })
    await expect(taskService.userExists("user-1")).resolves.toEqual({
      _id: "user-1",
    })
  })
})
