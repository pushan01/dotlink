FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DOTLINK_HOST=0.0.0.0 \
    DOTLINK_MOUNT=/var/data PORT=10000 TZ=Asia/Shanghai
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin dotlink
COPY pyproject.toml LICENSE ./
COPY src/ ./src/
RUN python -m pip install --no-cache-dir .
COPY deploy/container.py /app/container.py
EXPOSE 10000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 CMD ["python", "/app/container.py", "health"]
ENTRYPOINT ["python", "/app/container.py"]
CMD ["serve"]
