FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bridge ./bridge

RUN useradd --system --no-create-home bridge
USER bridge

CMD ["python", "-m", "bridge"]
