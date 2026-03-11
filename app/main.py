"""Application entrypoint."""

from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates

from app.lifecycle import shutdown, startup
from app.routes import register_routes

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
app = FastAPI(title="Pi IP Camera Stream")


@app.on_event("startup")
def startup_event() -> None:
    startup()


@app.on_event("shutdown")
def shutdown_event() -> None:
    shutdown()


register_routes(app, templates)
