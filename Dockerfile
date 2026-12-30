FROM python:3.14-slim

RUN useradd --create-home app && mkdir /state && chown app /state
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .

USER app
# The embedding model is part of the image, so the containers work offline.
RUN python -c "from netops.retrieval import local_embedder; local_embedder()"
ENV HF_HUB_OFFLINE=1 PYTHONUNBUFFERED=1 NETOPS_DB=/state/state.db

ENTRYPOINT ["netops"]
