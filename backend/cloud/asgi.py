from backend.cloud.app import create_app
from backend.cloud.settings import Settings

app=create_app(Settings.from_env())
