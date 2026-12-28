# IoT-клієнт у режимі симулятора (для розгортання демонстраційного стенда).
# На Raspberry Pi клієнт встановлюється безпосередньо: pip install ".[rpi]" (див. README.md).
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DESKPICK_HOME=/data/robot
WORKDIR /app
COPY pyproject.toml README.md ./
COPY deskpick_iot ./deskpick_iot
RUN pip install --no-cache-dir . \
    && useradd --system --uid 10001 --home-dir /data robot \
    && mkdir -p /data/robot && chown -R robot /data
USER robot
EXPOSE 8443
CMD ["deskpick-iot", "run"]
