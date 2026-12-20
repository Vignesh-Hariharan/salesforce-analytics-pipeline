# Kestra's image ships Python 3.10 (Ubuntu 22.04), older than the pipeline's
# dependencies support. Add Python 3.12 and install the requirements once at
# build time instead of on every execution.
FROM kestra/kestra:v1.3.23

USER root
RUN python3 -m pip install --no-cache-dir uv==0.14.0 \
 && uv python install 3.12 \
 && uv venv /opt/pipeline-venv --python 3.12
COPY python/requirements.txt /tmp/requirements.txt
RUN uv pip install --no-cache --python /opt/pipeline-venv/bin/python -r /tmp/requirements.txt
ENV PATH="/opt/pipeline-venv/bin:${PATH}"
