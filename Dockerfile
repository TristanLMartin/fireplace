FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 1000 --create-home app
COPY fireplace.py build-loop.sh /app/
USER app
EXPOSE 8080
HEALTHCHECK --interval=2m --timeout=10s --start-period=1m \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=5)"
CMD ["python3", "-u", "/app/fireplace.py"]
