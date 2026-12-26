#!/bin/sh
# Run the evaluation tasks in a container, where commands the model picks cannot reach your files.
#
#     evals/docker.sh glm-5.3-flash-uncensored
#
# The run goes on if you disconnect. The same command shows it again, and once it has stopped,
# does the tasks that are still missing.
set -eu

model=${1:-}
if [ -z "$model" ]; then
    echo "usage: evals/docker.sh MODEL" >&2
    exit 2
fi
cd "$(dirname "$0")/.."
here=$(pwd -P)
key=$HOME/.config/malibu/api_key
image=${TUPAI_EVAL_IMAGE:-python:3.13-slim}
name=tupai-eval

if ! command -v docker >/dev/null; then
    echo "Docker is not installed. On Ubuntu: sudo apt-get install -y docker.io" >&2
    exit 2
fi
if docker info >/dev/null 2>&1; then
    docker() { command docker "$@"; }
elif sudo docker info >/dev/null 2>&1; then
    docker() { sudo docker "$@"; }
else
    echo "Docker is installed but not running. Try: sudo systemctl start docker" >&2
    exit 2
fi
if [ ! -s "$key" ]; then
    echo "There is no Malibu key in $key." >&2
    exit 2
fi

running=$(docker ps --quiet --filter "name=^$name\$")
if [ -z "$running" ]; then
    docker rm "$name" >/dev/null 2>&1 || true
    version=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' src/tupai/__init__.py)
    results=results/$(echo "$model" | tr '/: ' '___')-$version.json
    mkdir -p results
    # No capabilities, no way to gain any, a read-only copy of tupai, and only one folder to write
    # to. The key has to be in there, because the agent runs in there too.
    docker run --detach --name "$name" \
        --user "$(id -u):$(id -g)" --cap-drop ALL --security-opt no-new-privileges \
        --memory 2g --pids-limit 256 --tmpfs /tmp:exec,mode=1777 \
        --mount "type=bind,src=$here,dst=/tupai,readonly" \
        --mount "type=bind,src=$here/results,dst=/tupai/results" \
        --mount "type=bind,src=$key,dst=/home/eval/.config/malibu/api_key,readonly" \
        --workdir /tupai --env HOME=/home/eval --env PYTHONPATH=/tupai/src \
        --env PYTHONDONTWRITEBYTECODE=1 --env PYTHONUNBUFFERED=1 \
        "$image" python3 -m evals.run -m "$model" --out "$results" >/dev/null
    echo "Started. You can close this window; the run goes on without it."
fi
docker logs --follow "$name"
exit "$(docker wait "$name")"
