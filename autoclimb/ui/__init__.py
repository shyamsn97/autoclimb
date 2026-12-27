"""Project-owned dashboard settings. Research commands never import Gradio."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..core.trial import Trial


@dataclass(frozen=True)
class Dashboard:
    title: str | None = None
    accent: str = "teal"
    refresh_s: float = 3
    columns: int = 3
    panel: Callable[[Trial], None] | None = None

    def build(self, path: str | Path, *, name: str = "autoclimb"):
        """Return a Gradio Blocks app, also usable inside a project-owned layout."""
        try:
            from .dashboard import build
        except ModuleNotFoundError as exc:
            if exc.name != "gradio":
                raise
            raise RuntimeError(
                f"Install the ui extra: uv run --extra ui {name} ui (or pip install 'autoclimb[ui]')"
            ) from exc
        return build(Path(path).resolve(), self, name)

    def launch(self, path, *, name: str, host: str, port: int, open_browser: bool) -> None:
        app = self.build(path, name=name)
        import gradio as gr

        app.launch(
            server_name=host,
            server_port=port,
            inbrowser=open_browser,
            share=False,
            theme=gr.themes.Base(primary_hue=self.accent, font=["system-ui", "sans-serif"]),
            footer_links=[],
            run_history=False,
        )
