FROM python:3.11-slim AS writer
WORKDIR /app
COPY deploy/requirements.txt /app/deploy/requirements.txt
RUN pip install --no-cache-dir -r deploy/requirements.txt
COPY deploy /app/deploy
COPY schemas /app/schemas
COPY tests/e2e /app/tests/e2e
CMD ["python", "-m", "deploy.writer"]
FROM writer AS slab
RUN pip install --no-cache-dir pyyaml
COPY edge /app/edge
COPY slab /app/slab
CMD ["python", "-m", "slab.runner"]
FROM writer AS edge
RUN pip install --no-cache-dir numpy pandas pyyaml && pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu
COPY edge /app/edge
COPY replayer /app/replayer
COPY nilm /app/nilm
COPY models/cnn.pt /app/models/cnn.pt
COPY samples/h01_30days.csv /app/samples/h01_30days.csv
