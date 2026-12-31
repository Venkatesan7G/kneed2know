FROM python:3.12-slim
ENV FASTEMBED_CACHE_PATH=/opt/models
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir . \
 && python -c "from need2know import embed; embed.model(); embed.ranker()"
# The model is in the image; never try to download at run time.
ENV HF_HUB_OFFLINE=1
RUN useradd -r app && install -d -o app /var/lib/need2know
USER app
CMD ["uvicorn", "need2know.app:app", "--host", "0.0.0.0", "--port", "8000"]
