"""MCP Doctor's composition root: makes the store, the doctor, the tools,
the page and its routes, and serves them."""

from pathlib import Path

from kit import App, Config, HttpAgi, Jobs, ToolRegistry, serve

from app.client import open_client
from app.doctor import Doctor
from app.routes import Routes
from app.store import DoctorStore
from app.tools import all_tools

INSTRUCTIONS = ("MCP Doctor tests other MCP servers. Start with inspect_server (a url, or a command for a stdio "
                "server), then lint_server for a grade, snapshot_server to catch later changes, call_tool and "
                "fuzz_server to try tools, export_report to keep the report.")


def build(cfg: Config, agi=None, opener=open_client) -> App:
    jobs = Jobs(workers=2)
    store = DoctorStore(cfg.data_path("doctor.db"))
    doctor = Doctor(cfg, store, agi if agi is not None else HttpAgi(cfg.agi_url, cfg.key), opener)
    app = App(cfg, ToolRegistry(all_tools(doctor, jobs)), instructions=INSTRUCTIONS, jobs=jobs)
    app.page(Path(__file__).resolve().parent / "ui", subtitle="Test, lint, grade and watch MCP servers")
    Routes(app, doctor, jobs)
    app.doctor = doctor
    return app


if __name__ == "__main__":
    application = build(Config.from_env())
    application.doctor.start_watching()
    serve(application)
