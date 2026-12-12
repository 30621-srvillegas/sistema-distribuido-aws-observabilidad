FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --system transacciones \
    && useradd --system --gid transacciones transacciones

COPY app.py auth.py database.py metricas.py ./

USER transacciones
EXPOSE 5001

CMD ["gunicorn", "--bind", "0.0.0.0:5001", "--workers", "1", "--no-control-socket", "app:create_app()"]
