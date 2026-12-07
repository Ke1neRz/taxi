FROM apache/superset:4.1.1

USER root
RUN /usr/local/bin/pip install --no-cache-dir \
    --target="$(/app/.venv/bin/python -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')" \
    "clickhouse-connect>=0.8.0,<1.0.0"

COPY --chown=superset:superset docker/superset/entrypoint.sh /app/superset-entrypoint.sh
COPY --chown=superset:superset docker/superset/bootstrap.py /app/bootstrap.py
RUN chmod +x /app/superset-entrypoint.sh

USER superset
ENTRYPOINT ["/app/superset-entrypoint.sh"]