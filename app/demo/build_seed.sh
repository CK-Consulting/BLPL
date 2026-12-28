#!/usr/bin/env bash
# Take the demo project through the whole pipeline, with the stand-in model
# answering the one stage that asks a model. Runs while the image is built.
#
#     build_seed.sh <project folder> <KiCad's 3D model folder>
set -euo pipefail

project=$1
models=$2
here=$(cd "$(dirname "$0")" && pwd)

python3 -m uvicorn app.demo_llm:app --host 127.0.0.1 --port 8191 --log-level warning &
llm=$!
trap 'kill "$llm" 2>/dev/null || true' EXIT

for _ in $(seq 1 50); do
    if python3 -c 'import urllib.request as u; u.build_opener(u.ProxyHandler({})).open("http://127.0.0.1:8191/health", timeout=1)' 2>/dev/null; then
        break
    fi
    sleep 0.2
done

export HDM_LLM_CHAIN='[{"provider":"openai-compatible","endpoint":"demo","id":"demo","model":"scripted-demo","base_url":"http://127.0.0.1:8191/v1","key_env":""}]'
export NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost

blpl() { python3 -m blpl.core.cli "$@"; }

blpl doctor --project-dir "$project"
# The models are fetched halfway: the board has to exist before anyone can say
# which ones it uses, and the last stage builds the 3D assembly out of them.
blpl run --project-dir "$project" --to stage6
python3 "$here/fetch_models.py" "$project" "$models"
blpl run --project-dir "$project" --from stage6a

# Some of what the review stage writes is readable by its owner alone, and the
# demo does not run as the user that ran this.
chmod -R a+rX "$project"
