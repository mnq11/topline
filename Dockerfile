# Topline - production image (standard library only; nothing to pip install).
FROM python:3.12-slim
RUN useradd --create-home --uid 10001 topline && mkdir /data && chown topline /data
WORKDIR /app
COPY --chown=topline server ./server
COPY --chown=topline web ./web
COPY --chown=topline seed ./seed
COPY --chown=topline templates ./templates
USER topline
ENV TOPLINE_PRODUCTION=1 TOPLINE_DB=/data/topline.db HOST=0.0.0.0 PORT=8080 TOPLINE_TRUST_PROXY=1 PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8080/readyz',timeout=2)"
CMD ["python", "server/app.py"]
