FROM python:3.12-slim
WORKDIR /app
COPY server/ server/
COPY web/ web/
ENV STICKY_DATA=/data/board.json
EXPOSE 8787
# Bind address and allow-lists come from the environment (STICKY_HOST, STICKY_ALLOW_FROM, STICKY_ALLOW_HOST); see compose.yml.
CMD ["python3", "-u", "server/server.py"]
