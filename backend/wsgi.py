from app import create_app
from services.integrity_scheduler import init_integrity_scheduler


app = create_app()
init_integrity_scheduler(app)
