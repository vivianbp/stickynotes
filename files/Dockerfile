FROM python:3.12-slim
WORKDIR /app
COPY stickyfiles.py .
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8788
# Roots, bind address and allowed clients come from the environment (see compose.yml).
CMD ["python3", "-u", "stickyfiles.py"]
