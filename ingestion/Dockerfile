FROM python:3.12-slim
WORKDIR /app
COPY ingestion/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY ingestion/ ./
COPY configurations ./configurations
CMD ["python", "-u", "main.py"]
