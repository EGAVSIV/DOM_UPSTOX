FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 CLOUD=1 DATA_DIR=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
VOLUME ["/data"]
EXPOSE 8000
CMD ["python", "run.py", "--no-browser"]
