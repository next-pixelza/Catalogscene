FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
ENV DATABASE_URL=sqlite:////data/app.db STORAGE_DIR=/data/files MARKETFORGE_CONFIG=/data/config.env
RUN mkdir -p /data/files
VOLUME /data
# ONE process only: background jobs run in-process
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
