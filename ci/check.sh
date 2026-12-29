#!/bin/sh
# Tests, arm64 image build and smoke test; shared by ci.yml and release.yml.
# Usage: ci/check.sh IMAGE
set -eu
image=$1
name=smoke-$$

python -m pip install -q -r tests/requirements.txt
python -m pytest -q

docker build --label "org.opencontainers.image.source=https://github.com/${GITHUB_REPOSITORY:?}" -t "$image" .

# The logs are the only clue when the container dies before answering
cleanup() {
  status=$?
  [ "$status" -eq 0 ] || docker logs "$name" || true
  docker rm -f "$name" >/dev/null 2>&1 || true
  exit "$status"
}
trap cleanup EXIT

# Hardened run; a tmpfs gives a /data writable by uid 1000
docker run -d --name "$name" --user 1000:1000 --read-only --cap-drop ALL \
  --security-opt no-new-privileges --tmpfs /data:uid=1000,gid=1000 \
  -e TMPDIR=/data "$image" >/dev/null

# Run inside the container so no port has to be published
docker exec -i "$name" python - <<'PY'
import time

import httpx

url = "http://127.0.0.1:8080"
for _ in range(30):
    try:
        httpx.get(f"{url}/api/config").raise_for_status()
        httpx.get(f"{url}/static/fonts/dm-sans-latin.woff2").raise_for_status()
        break
    except httpx.HTTPError:
        time.sleep(1)
else:
    raise SystemExit("/api/config did not answer in 30 s")

r = httpx.post(f"{url}/api/upload", data={"item_id": "i1", "session_id": "s1"},
               files={"file": ("a.jpg", b"x")})
assert r.status_code == 401, f"upload without token: {r.status_code}, expected 401"
print("smoke test passed")
PY
