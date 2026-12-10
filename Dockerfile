FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

ARG REQUIREMENTS=requirements.txt
COPY requirements.txt requirements-dev.txt ./
# The cache mount keeps downloaded wheels between rebuilds.
RUN --mount=type=cache,target=/root/.cache/pip pip install -r ${REQUIREMENTS}

COPY . .

# CSS is compiled on the host (npm run css:build) and committed to static/dist.
RUN SECRET_KEY=build DATABASE_URL=sqlite:////tmp/build.db \
    python manage.py collectstatic --noinput --settings=asgt_hub.settings.prod

RUN useradd --create-home --uid 1000 app && mkdir -p /app/media && chown -R app /app
USER app

EXPOSE 8000
CMD ["gunicorn", "asgt_hub.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--access-logfile", "-"]
