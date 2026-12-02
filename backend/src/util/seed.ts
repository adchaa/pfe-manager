import mongoose from "mongoose"
import bcrypt from "bcrypt"
import { env } from "../config/env"
import { User } from "../models/user"
import { Project } from "../models/project"
import { Sprint } from "../models/sprint"
import { UserStory } from "../models/userStory"
import { Task } from "../models/task"
import { Meeting } from "../models/meeting"
import { TaskHistory } from "../models/taskHistory"
import { ReportVersion } from "../models/reportVersion"
import { Validation } from "../models/validation"
import {
  UserRole,
  ProjectState,
  SprintStatus,
  TaskStatus,
  MeetingStatus,
  RefModel,
} from "../models/enums"

// Credentials used by the measurement stack. They are also the defaults in
// compose.yaml and in the Node measurement helpers; keep the three in sync.
export const SEED_CREDENTIALS = {
  student: { email: "john@example.com", password: "password123" },
  academicSupervisor: { email: "smith@univ.com", password: "password123" },
  companySupervisor: { email: "johnson@company.com", password: "password123" },
}

const DAY = 24 * 60 * 60 * 1000

/** Idempotent: upserts on natural keys so it is safe to run on every start. */
export async function seedDatabase() {
  try {
    await mongoose.connect(env.MONGODB_URI)

    const hashedPassword = await bcrypt.hash("password123", 10)

    const student = (
      await User.findOneAndUpdate(
        { email: SEED_CREDENTIALS.student.email },
        {
          $set: {
            firstName: "John",
            lastName: "Doe",
            password: hashedPassword,
            role: UserRole.ETUDIANT,
            isActive: true,
          },
        },
        { upsert: true, new: true, setDefaultsOnInsert: true },
      )
    )!

    const academicSupervisor = (
      await User.findOneAndUpdate(
        { email: SEED_CREDENTIALS.academicSupervisor.email },
        {
          $set: {
            firstName: "Dr. Smith",
            lastName: "Academic",
            password: hashedPassword,
            role: UserRole.ENCADRANT_UNIVERSITAIRE,
            isActive: true,
          },
        },
        { upsert: true, new: true, setDefaultsOnInsert: true },
      )
    )!

    const companySupervisor = (
      await User.findOneAndUpdate(
        { email: SEED_CREDENTIALS.companySupervisor.email },
        {
          $set: {
            firstName: "Ms. Johnson",
            lastName: "Company",
            password: hashedPassword,
            role: UserRole.ENCADRANT_ENTREPRISE,
            isActive: true,
          },
        },
        { upsert: true, new: true, setDefaultsOnInsert: true },
      )
    )!

    const project = (
      await Project.findOneAndUpdate(
        { title: "Sample Project", student: student._id },
        {
          $set: {
            description: "A sample project for seeding",
            state: ProjectState.ACTIVE,
            academicSupervisor: academicSupervisor._id,
            companySupervisor: companySupervisor._id,
            startDate: new Date(),
            endDate: new Date(Date.now() + 60 * DAY),
          },
        },
        { upsert: true, new: true, setDefaultsOnInsert: true },
      )
    )!

    const sprint = (
      await Sprint.findOneAndUpdate(
        { projectId: project._id, title: "Sprint 1" },
        {
          $set: {
            startDate: new Date(Date.now() + DAY),
            endDate: new Date(Date.now() + 40 * DAY),
            order: 1,
            status: SprintStatus.IN_PROGRESS,
          },
        },
        { upsert: true, new: true, setDefaultsOnInsert: true },
      )
    )!

    const userStory = (
      await UserStory.findOneAndUpdate(
        { sprintId: sprint._id, title: "As a user, I want to login" },
        {
          $set: {
            description: "User authentication feature",
            priority: 1,
          },
        },
        { upsert: true, new: true, setDefaultsOnInsert: true },
      )
    )!

    const inProgressTask = (
      await Task.findOneAndUpdate(
        { userStoryId: userStory._id, title: "Implement login form" },
        {
          $set: {
            description: "Create UI for login",
            estimatedHours: 8,
            status: TaskStatus.IN_PROGRESS,
            assignedId: student._id,
          },
        },
        { upsert: true, new: true, setDefaultsOnInsert: true },
      )
    )!

    // A Done task gives EP-1 and SD-1 a validation workflow to observe.
    const doneTask = (
      await Task.findOneAndUpdate(
        { userStoryId: userStory._id, title: "Write the final report" },
        {
          $set: {
            description: "Deliver the end-of-project report",
            estimatedHours: 4,
            status: TaskStatus.DONE,
            assignedId: student._id,
          },
        },
        { upsert: true, new: true, setDefaultsOnInsert: true },
      )
    )!

    const meeting = (
      await Meeting.findOneAndUpdate(
        { projectId: project._id, title: "Sprint Planning Meeting" },
        {
          $set: {
            plannedDate: new Date(),
            refs: [
              {
                referredToId: userStory._id,
                referredToModel: RefModel.UserStory,
              },
            ],
            status: MeetingStatus.PLANNED,
            plannedBy: student._id,
          },
        },
        { upsert: true, new: true, setDefaultsOnInsert: true },
      )
    )!

    await TaskHistory.findOneAndUpdate(
      {
        taskId: inProgressTask._id,
        toStatus: TaskStatus.IN_PROGRESS,
        changedBy: student._id,
      },
      {
        $set: {
          fromStatus: TaskStatus.TO_DO,
          reason: "Started working on the task",
        },
      },
      { upsert: true, setDefaultsOnInsert: true },
    )

    await ReportVersion.findOneAndUpdate(
      { projectId: project._id, versionNumber: 1 },
      {
        $set: {
          fileUrl: "https://example.com/report.pdf",
          notes: "Initial report",
          uploadedBy: student._id,
        },
      },
      { upsert: true, setDefaultsOnInsert: true },
    )

    await Validation.findOneAndUpdate(
      { taskId: inProgressTask._id, validatorId: academicSupervisor._id },
      {
        $set: {
          status: "VALIDATED",
          meetingId: meeting._id,
          note: "Looks good",
        },
      },
      { upsert: true, setDefaultsOnInsert: true },
    )

    // The done task stays unvalidated on purpose: supervisors get a Validate
    // button to inspect, students get the "Not validated yet" badge.
    console.log("Database seeded successfully (measurement dataset is ready)")
  } catch (error) {
    console.error("Error seeding database:", error)
    throw error
  } finally {
    await mongoose.disconnect()
    console.log("Disconnected from MongoDB")
  }
}

seedDatabase()
