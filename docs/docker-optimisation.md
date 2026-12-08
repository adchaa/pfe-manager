# Docker image optimisation: single-stage vs multi-stage

This document records the measured effect of building the `backend` and
`frontend` images as **one stage** (build toolchain and runtime in the same
image) versus **multiple stages** (build in one image, copy only the artefact
into a small runtime image).

All numbers were measured on the local machine with Docker 29.10.1 and Docker
Compose 5.8.1, using the pinned base images already referenced by the project.
Both variants were started with Compose and passed their health checks.

## Results

| Image     | Single stage  | Multi-stage  | Saved         | Reduction  |
| --------- | ------------- | ------------ | ------------- | ---------- |
| backend   | 634.9 MB      | 390.9 MB     | 244.0 MB      | 38.4 %     |
| frontend  | 875.9 MB      | 95.0 MB      | 780.9 MB      | 89.2 %     |
| **total** | **1510.8 MB** | **485.9 MB** | **1024.9 MB** | **67.8 %** |

Exact byte sizes reported by `docker image inspect`:

| Image    | Single stage (bytes) | Multi-stage (bytes) |
| -------- | -------------------- | ------------------- |
| backend  | 634 898 675          | 390 906 264         |
| frontend | 875 923 695          | 95 040 564          |
