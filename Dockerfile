FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
WORKDIR /app
COPY requirements.txt pyproject.toml ./
COPY LICENSE README.md ./
RUN pip install --no-cache-dir -r requirements.txt
COPY api/*.py api/
COPY api/db/*.sql api/db/
COPY apis/__init__.py apis/refusals.py apis/
COPY apis/model/*.py apis/model/fit_profiles.json apis/model/
COPY apis/model/db/*.sql apis/model/db/
COPY client/*.py client/
COPY rehearsal/*.py rehearsal/
COPY runtime_config.py context_window.py work_stops.py model_limits.py funding.py context_composition.py ./
COPY dialogue.py dialogue_store.py request_funding.py ./
COPY history/ history/
COPY agent_context.py ./
COPY lifecycle/__init__.py lifecycle/tool_grants.py lifecycle/
COPY inside/*.py inside/
COPY apis/being/ apis/being/
COPY apis/memory/*.py apis/memory/
COPY identity/ identity/
COPY beings/prime/*.json beings/prime/outside_about.py beings/prime/
COPY beings/e2e_inside/*.json beings/e2e_inside/
COPY beings/gemel/*.json beings/gemel/
COPY beings/face/*.json beings/face/
COPY beings/experiments.json beings/
COPY tools/e2e/__init__.py tools/e2e/about.py tools/e2e/
COPY witness/*.py witness/
COPY outsides/ outsides/
COPY scripts/*.py scripts/
COPY host/*.py host/
COPY services/ services/
COPY installation.example.json ./
ENTRYPOINT ["python", "-m", "api.container"]
