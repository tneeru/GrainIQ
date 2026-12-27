FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GRAINIQ_HOST=0.0.0.0

COPY app.py csv_analysis.py llm_analysis.py ./
COPY web ./web

EXPOSE 8000
CMD ["python", "app.py"]
