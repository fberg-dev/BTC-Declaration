FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir /data && chown 99:100 /data
COPY *.py .
COPY templates templates
USER 99:100
RUN python -m unittest
EXPOSE 8080
CMD ["gunicorn","--no-control-socket","--bind=0.0.0.0:8080","--workers=1","--threads=4","app:app"]
