# Repository Conventions

These rules apply to the entire repository. `AGENTS.md` files in subdirectories may add instructions specific to those directories.

## Git Workflow and Collaboration

- Maintain at least three branch levels:
  - `main`: stable branch and production reference;
  - `develop`: integration branch;
  - a `feature/*` or `refactor/*` branch for each action in the plan.
- Use consistent commit messages with the following prefixes: `feat:`, `fix:`, `refactor:`, `test:`, `ci:`, `docs:`, and `chore:`.
- Merge at least four pull requests into `develop`. Each PR must be reviewed and commented on by another team member.
- Include code review in the action plan as a response to a root cause.
- Protect `main`: no direct pushes. All merges into `main` must go through a pull request and a green pipeline.

## Working Guidelines

- Follow the conventions and instructions for the relevant subdirectory, especially `measurement/AGENTS.md` for quality measurements.
- Keep changes relevant to the task and avoid modifying pre-existing working files unless necessary.
