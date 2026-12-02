// Read-only MongoDB probe for the security measurements that must inspect
// stored state: password hashing (SE-18), the audit journal (SE-33) and the
// validation traceability records (SE-35). It also deletes the throwaway
// account created by the lockout probe (SE-28) so the measurement leaves no
// residue.
//
// Output is a single JSON object on stdout. Secrets (the password hash) are
// never printed: only the bcrypt prefix and cost are returned.

import { MongoClient, ObjectId } from "mongodb";

const mode = process.argv[2];
const email = process.env.MEASUREMENT_DB_EMAIL || "";
const uri = process.env.MEASUREMENT_MONGODB_URI || "";

function emit(value) {
  process.stdout.write(`${JSON.stringify(value)}\n`);
}

if (!uri) {
  emit({ error: "MEASUREMENT_MONGODB_URI n'est pas défini." });
  process.exit(1);
}

const client = new MongoClient(uri, {
  serverSelectionTimeoutMS: 8000,
  connectTimeoutMS: 8000,
});

try {
  await client.connect();
  const db = client.db();

  if (mode === "user") {
    const user = await db.collection("users").findOne({ email });
    if (!user) {
      emit({ found: false });
    } else {
      const hash = String(user.password || "");
      const match = /^\$2[aby]\$(\d\d)\$/.exec(hash);
      emit({
        found: true,
        bcrypt: /^\$2[aby]\$/.test(hash),
        cost: match ? Number(match[1]) : null,
        prefix: hash.slice(0, 7),
        length: hash.length,
      });
    }
  } else if (mode === "audit") {
    const history = db.collection("taskhistories");
    const total = await history.countDocuments();
    const docs = await history
      .find({}, { projection: { changedBy: 1, createdAt: 1, fromStatus: 1, toStatus: 1 } })
      .limit(50)
      .toArray();
    emit({
      total,
      sampled: docs.length,
      with_actor: docs.filter((doc) => doc.changedBy).length,
      with_timestamp: docs.filter((doc) => doc.createdAt).length,
      with_transition: docs.filter((doc) => doc.toStatus).length,
    });
  } else if (mode === "validations") {
    const validations = db.collection("validations");
    const total = await validations.countDocuments();
    const docs = await validations
      .find({}, { projection: { validatorId: 1, createdAt: 1, status: 1 } })
      .limit(50)
      .toArray();
    emit({
      total,
      sampled: docs.length,
      with_actor: docs.filter((doc) => doc.validatorId).length,
      with_timestamp: docs.filter((doc) => doc.createdAt).length,
      with_decision: docs.filter((doc) => doc.status).length,
    });
  } else if (mode === "fixtures") {
    // Returns the identifiers the write probes need to build throwaway
    // fixtures inside the test student's own project.
    const user = await db.collection("users").findOne({ email });
    if (!user) {
      emit({ error: `Utilisateur introuvable : ${email}` });
      process.exitCode = 1;
    } else {
      const project = await db.collection("projects").findOne({ student: user._id });
      if (!project) {
        emit({ error: "Aucun projet pour le compte de test." });
        process.exitCode = 1;
      } else {
        const sprint = await db
          .collection("sprints")
          .findOne({ projectId: project._id }, { sort: { createdAt: 1 } });
        const story = sprint
          ? await db
              .collection("userstories")
              .findOne({ sprintId: sprint._id }, { sort: { createdAt: 1 } })
          : null;
        const task = story
          ? await db
              .collection("tasks")
              .findOne({ userStoryId: story._id }, { sort: { createdAt: 1 } })
          : null;
        emit({
          user_id: String(user._id),
          project_id: String(project._id),
          sprint_id: sprint ? String(sprint._id) : null,
          user_story_id: story ? String(story._id) : null,
          task_id: task ? String(task._id) : null,
          academic_supervisor: project.academicSupervisor
            ? String(project.academicSupervisor)
            : null,
          company_supervisor: project.companySupervisor
            ? String(project.companySupervisor)
            : null,
        });
      }
    }
  } else if (mode === "delete-task") {
    const taskId = process.env.MEASUREMENT_DB_TASK || "";
    if (!taskId) {
      emit({ error: "MEASUREMENT_DB_TASK n'est pas défini." });
      process.exitCode = 1;
    } else {
      const histories = await db
        .collection("taskhistories")
        .deleteMany({ taskId: new ObjectId(taskId) });
      const tasks = await db
        .collection("tasks")
        .deleteMany({ _id: new ObjectId(taskId) });
      emit({ tasks: tasks.deletedCount, histories: histories.deletedCount });
    }
  } else if (mode === "delete-project") {
    const projectId = process.env.MEASUREMENT_DB_PROJECT || "";
    if (!projectId) {
      emit({ error: "MEASUREMENT_DB_PROJECT n'est pas défini." });
      process.exitCode = 1;
    } else {
      const _id = new ObjectId(projectId);
      const sprints = await db.collection("sprints").find({ projectId: _id }).toArray();
      const sprintIds = sprints.map((sprint) => sprint._id);
      const stories = await db
        .collection("userstories")
        .find({ sprintId: { $in: sprintIds } })
        .toArray();
      const storyIds = stories.map((story) => story._id);
      const tasks = await db
        .collection("tasks")
        .find({ userStoryId: { $in: storyIds } })
        .toArray();
      const taskIds = tasks.map((task) => task._id);
      const histories = await db
        .collection("taskhistories")
        .deleteMany({ taskId: { $in: taskIds } });
      const removedTasks = await db
        .collection("tasks")
        .deleteMany({ _id: { $in: taskIds } });
      const removedStories = await db
        .collection("userstories")
        .deleteMany({ _id: { $in: storyIds } });
      const removedSprints = await db
        .collection("sprints")
        .deleteMany({ _id: { $in: sprintIds } });
      const removed = await db.collection("projects").deleteOne({ _id });
      emit({
        projects: removed.deletedCount,
        sprints: removedSprints.deletedCount,
        stories: removedStories.deletedCount,
        tasks: removedTasks.deletedCount,
        histories: histories.deletedCount,
      });
    }
  } else if (mode === "delete-user") {
    const user = await db.collection("users").findOne({ email });
    if (!user) {
      emit({ deleted: 0, refresh_tokens: 0 });
    } else {
      const tokens = await db.collection("refreshtokens").deleteMany({ user: user._id });
      const removed = await db.collection("users").deleteOne({ _id: user._id });
      emit({ deleted: removed.deletedCount, refresh_tokens: tokens.deletedCount });
    }
  } else {
    emit({ error: `Mode inconnu : ${mode}` });
    process.exitCode = 1;
  }
} catch (error) {
  emit({ error: String(error && error.message ? error.message : error) });
  process.exitCode = 1;
} finally {
  await client.close().catch(() => {});
}
