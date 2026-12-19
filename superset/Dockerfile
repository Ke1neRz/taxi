FROM apache/superset:4.1.1

USER root
RUN python -m pip install --no-cache-dir \
    "clickhouse-connect>=0.8.0,<1.0.0" \
    "psycopg2-binary>=2.9,<3"

COPY --chown=superset:superset entrypoint.sh /app/superset-entrypoint.sh
COPY --chown=superset:superset bootstrap.py /app/bootstrap.py
COPY --chown=superset:superset superset_client.py /app/superset_client.py
COPY --chown=superset:superset provision_dashboard.py /app/provision_dashboard.py
COPY --chown=superset:superset build_dashboard.py /app/build_dashboard.py
COPY --chown=superset:superset verify_all.py /app/verify_all.py

RUN sed -i 's/\r$//' /app/superset-entrypoint.sh \
    && chmod +x /app/superset-entrypoint.sh

ENV SUPERSET_LOAD_EXAMPLES=no
USER superset
EXPOSE 8088
ENTRYPOINT ["/app/superset-entrypoint.sh"]
