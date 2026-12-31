"""Everyone's access from their roles, and the sample documents if there are none yet.

Needs the gateway up, GATEWAY_URL and ADMIN_TOKEN.
"""
import os

import httpx

r = httpx.post(f"{os.environ['GATEWAY_URL']}/admin/sync", timeout=120,
               headers={"Authorization": f"Bearer {os.environ['ADMIN_TOKEN']}"})
print("access set for", r.raise_for_status().json()["users"], "users")
