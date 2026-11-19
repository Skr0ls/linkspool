FROM python:3.13-slim

ARG APP_UID=1000
ARG APP_GID=1000
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir '.[server]' \
    && install -d -m 0700 -o "$APP_UID" -g "$APP_GID" \
        /var/lib/liberty/subscription /var/lib/liberty/tokens
USER ${APP_UID}:${APP_GID}
