from pathlib import Path

from fastapi.templating import Jinja2Templates

from src.web.events.event_formatting import event_value


WEB_DIR = Path(__file__).parent
templates = Jinja2Templates(directory=WEB_DIR / "templates")

templates.env.filters["event_value"] = event_value
