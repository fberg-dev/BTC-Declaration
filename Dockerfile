FROM python:3.12-slim
LABEL net.unraid.docker.webui="http://[IP]:[PORT:8080]/"
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir /data && chown 99:100 /data
COPY *.py .
COPY templates templates
USER 99:100
RUN python -m unittest
EXPOSE 8080
USER 0
CMD ["python","entrypoint.py"]
