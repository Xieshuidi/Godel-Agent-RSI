FROM python:3.10-slim@sha256:6ff506466f8b1e981719b468cc0023b8ef000b983cdec0eafe119d01f379e31d AS proxy

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PIP_NO_CACHE_DIR=1

COPY requirements.lock /app/requirements.lock

RUN pip install --no-cache-dir \
    -r /app/requirements.lock

COPY api_proxy.py /app/api_proxy.py

RUN useradd --create-home --uid 10001 agent \
    && mkdir -p /app/results /ledger \
    && chown agent:agent /ledger \
    && chown -R agent:agent /app

USER 10001:10001

CMD ["uvicorn", "api_proxy:app", "--host", "0.0.0.0", "--port", "8000"]

FROM python:3.10-slim@sha256:6ff506466f8b1e981719b468cc0023b8ef000b983cdec0eafe119d01f379e31d AS solver
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV RSI_CONTAINER_WORKER=1
COPY src/solver_worker.py /app/solver_worker.py
RUN useradd --uid 10001 --no-create-home worker
USER 10001:10001
CMD ["python", "-I", "/app/solver_worker.py"]
