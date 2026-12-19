"""Run chbot locally. Set CHBOT_MODE=production for a configured retrieval stack."""

import os

import uvicorn
from dotenv import load_dotenv

load_dotenv()
os.environ.setdefault("CHBOT_MODE", "demo")
if os.environ["CHBOT_MODE"].lower() == "demo" and not os.getenv("CHBOT_REDIS_URL"):
    os.environ.setdefault("CHBOT_REDIS_ENABLED", "false")


if __name__ == "__main__":
    uvicorn.run(
        "app.service_api:app",
        host=os.getenv("CHBOT_API_HOST", "127.0.0.1"),
        port=int(os.getenv("CHBOT_API_PORT", "8000")),
        workers=1,
        proxy_headers=True,
        access_log=False,
    )
