FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 ATAC_HOST=0.0.0.0 ATAC_PORT=8000 ATAC_HTTPS=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --system --uid 10001 --create-home atac && mkdir instance && chown atac instance
COPY *.py schema.sql ./
COPY static/ static/
COPY templates/ templates/
USER atac
EXPOSE 8000
CMD ["python", "app.py"]
