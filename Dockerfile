FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements*.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt && useradd --create-home app
COPY --chown=app:app . .
RUN mkdir -p /app/instance/uploads/schematics \
    && chmod 0700 /app/instance/uploads/schematics \
    && chown -R app:app /app/instance \
    && chown app:app /app
USER app
EXPOSE 5000
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "1", "--threads", "4", "wsgi:app"]
