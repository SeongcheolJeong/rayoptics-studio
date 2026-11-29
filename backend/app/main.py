"""Compatibility entry point for the earlier web workbench."""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .engine_api import engine_router
from .service import RayOpticsStore


app = FastAPI(title="RayOptics Web Workbench", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:4173",
        "http://127.0.0.1:4173",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

store = RayOpticsStore()


app.include_router(engine_router(store))
