
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from .routers import readings

app = FastAPI(title="S109 Weather API", version="1.0.0")

# Allow your RN dev host (Metro) and any web host you’ll use
origins = [
    "http://localhost:8081",  # Metro bundler (RN)
    "http://localhost:5173",  # web dev (if you add RN for web)
    "http://127.0.0.1:5173",
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins, allow_credentials=True,
    allow_methods=["*"], allow_headers=["*"]
)
app.include_router(readings.router)
