#!/usr/bin/env bash
set -euo pipefail
umask 077
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
cd /opt/work-os-production
exec 9>release.lock
flock -w 180 9
read -r -t 15 digest
[[ "$digest" =~ ^sha256:[a-f0-9]{64}$ ]] || exit 1
read -r -t 15 payload
candidate=$(mktemp /opt/work-os-production/env.XXXXXXXX)
docker_config=""
replacing=0
cleanup() {
  local result=$?
  if (( result != 0 && replacing )); then
    docker rm -f work-os-production-candidate >/dev/null 2>&1 || true
    docker rename work-os-production-previous work-os-production-candidate
    docker start work-os-production-candidate >/dev/null
  fi
  rm -f "$candidate"
  [[ -z "$docker_config" ]] || rm -rf "$docker_config"
}
trap cleanup EXIT
docker_config=$(mktemp -d /opt/work-os-production/docker.XXXXXXXX)
export DOCKER_CONFIG="$docker_config"
printf '%s' "$payload" | python3 -c 'import json,sys; v=json.load(sys.stdin); required=("DATABASE_URL","AUTH_SECRET_KEY","R2_ENDPOINT_URL","R2_BUCKET","R2_ACCESS_KEY_ID","R2_SECRET_ACCESS_KEY","GHCR_TOKEN"); assert all(isinstance(v.get(k),str) and v[k] and not any(ord(c)<32 for c in v[k]) for k in required); assert v["R2_BUCKET"]=="work-os-production"; assert "ep-calm-poetry-bib77h2p-pooler.c-5.ap-southeast-1.aws.neon.tech" in v["DATABASE_URL"]; f=open(sys.argv[1],"w"); [f.write(k+"="+v[k]+"\n") for k in required if k!="GHCR_TOKEN"]; f.write("APP_ENV=production\nAPP_HOST=0.0.0.0\nAPP_PORT=8080\nSTORAGE_BACKEND=r2\nR2_REGION=auto\n"); f.close()' "$candidate"
printf '%s' "$payload" | python3 -c 'import json,sys; print(json.load(sys.stdin)["GHCR_TOKEN"],end="")' | docker login ghcr.io -u jinfenghua1990 --password-stdin >/dev/null
image="ghcr.io/jinfenghua1990/work-os-production@$digest"
docker pull "$image"
if docker container inspect work-os-production-previous >/dev/null 2>&1; then echo 'Previous container needs review.' >&2; exit 1; fi
if docker container inspect work-os-production-candidate >/dev/null 2>&1; then
  docker rename work-os-production-candidate work-os-production-previous
  replacing=1
  docker stop work-os-production-previous >/dev/null
fi
docker run -d --name work-os-production-candidate --restart unless-stopped --memory 768m --cpus 1 --env-file "$candidate" -p 127.0.0.1:18380:8080 "$image" >/dev/null
for i in $(seq 1 40); do
  if curl -fsS --max-time 5 http://127.0.0.1:18380/api/v1/health >/dev/null; then
    mv -f "$candidate" runtime.env
    if (( replacing )); then docker rm work-os-production-previous >/dev/null; replacing=0; fi
    echo "WORK-OS candidate healthy on 127.0.0.1:18380"
    exit 0
  fi
  sleep 3
done
docker logs --tail 30 work-os-production-candidate >&2
docker rm -f work-os-production-candidate >/dev/null
echo 'Health check failed' >&2
exit 1
