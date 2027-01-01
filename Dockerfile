FROM python:3.12.2

RUN apt-get update && \
    apt-get install -y --no-install-recommends git && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /DreamxBotz

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip --root-user-action=ignore && \
    pip install --no-cache-dir -r requirements.txt --root-user-action=ignore

COPY . .

# Fail the image build if the auto-delete worker regression returns.
RUN python -m py_compile database/auto_delete.py && \
    python tests/test_auto_delete_queue_throughput.py

CMD ["python3", "bot.py"]
