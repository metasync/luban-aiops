import uvicorn
from policy_center.app import app
from policy_center.core.runtime import PolicyCenterRunSettings


def run() -> None:
    settings = PolicyCenterRunSettings.from_env()
    uvicorn.run(app, host=settings.host, port=settings.port)