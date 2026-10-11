FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 AINEWS_HOME=/app
WORKDIR /app
COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt
COPY src ./src
COPY config ./config
RUN pip install --no-cache-dir -e . && useradd --system --uid 10001 ainews \
    && mkdir -p data logs && chown -R ainews /app/data /app/logs
USER ainews
CMD ["ainews", "run"]
