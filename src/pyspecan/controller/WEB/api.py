"""HTTP API"""
from fastapi import APIRouter, HTTPException, Response

from ...plots.format import export_filename


class API:
    def __init__(self, parent):
        self.parent = parent
        self.router = APIRouter(prefix="/api")

        @self.router.get("/status")
        def get_status():
            return {"clients": len(self.parent.ws.clients), "playing": self.parent.playing}

        @self.router.get("/state")
        def get_state():
            return self.parent.get_state()

        @self.router.get("/layout")
        def get_layout():
            """The plots as a --layout file"""
            return Response(self.parent.save_layout(), media_type="application/json",
                            headers={"Content-Disposition": 'attachment; filename="pyspecan-layout.json"'})

        @self.router.get("/instrument")
        def instrument():
            """The instrument's state as a file: layout, tuning, FFT size, traces and references (the "state_load" plot op
            recalls it)"""
            return Response(self.parent.save_state(), media_type="application/json",
                            headers={"Content-Disposition": 'attachment; filename="pyspecan-state.json"'})

        @self.router.get("/export/{pid}")
        def export(pid: str, what: str = "csv"):
            """A plot's latest frame as a file: what=csv its traces, table its marker table, json all of it"""
            try:
                with self.parent.lock:
                    text = self.parent.export(pid, what)
                    name = self.parent.plots.get(pid).NAME
            except (ValueError, KeyError) as e:
                raise HTTPException(404, str(e)) from e
            ext, media = ("json", "application/json") if what == "json" else ("csv", "text/csv")
            return Response(text, media_type=media,
                            headers={"Content-Disposition": f'attachment; filename="{export_filename(name, what, ext)}"'})

        @self.router.get("/report")
        def report(title: str = "pyspecan report"):
            """The plots' latest frames as one HTML page: drawings, readouts, tables and limit logs"""
            try:
                html = self.parent.report(title)
            except ValueError as e:
                raise HTTPException(404, str(e)) from e
            return Response(html, media_type="text/html",
                            headers={"Content-Disposition": 'attachment; filename="pyspecan-report.html"'})

        @self.router.get("/radios")
        def radios():
            try:
                return self.parent.radios()
            except Exception as e:
                raise HTTPException(400, str(e)) from e

        @self.router.get("/fs")
        def list_dir(path: str | None = None):
            try:
                return self.parent.list_dir(path)
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
