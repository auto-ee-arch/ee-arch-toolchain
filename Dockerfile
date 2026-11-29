FROM python:3.12.16-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/opt/arction/src

WORKDIR /opt/arction
COPY requirements.txt requirements-test.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt -r requirements-test.txt \
    && python -m pip check

COPY pyproject.toml ./
COPY src ./src
COPY tests ./tests
RUN printf '#!/bin/sh\nexec python -m arction "$@"\n' > /usr/local/bin/arction \
    && chmod 0755 /usr/local/bin/arction

WORKDIR /workspace
ENTRYPOINT ["arction"]
