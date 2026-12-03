from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from projecthub_backend.api.v1.auth import router as authRouter
from projecthub_backend.api.v1.workspaces import router as workspaces_router
from projecthub_backend.api.v1.projects import router as projects_router
from projecthub_backend.api.v1.task import router as tasks_router


app = FastAPI(title="ProjectHub API", version="0.1.0")

app.include_router(authRouter, prefix="/api/v1")
app.include_router(workspaces_router, prefix="/api/v1")
app.include_router(projects_router, prefix="/api/v1")
app.include_router(tasks_router, prefix="/api/v1")


app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", tags=["Health"])
def health_check() -> dict[str, str]:
    return {"status": "ok"}

@app.get("/")
def root():
    return {"status": "running"}
