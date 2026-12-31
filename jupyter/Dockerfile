FROM jupyter/scipy-notebook:latest

USER root
RUN pip install --no-cache-dir "clickhouse-connect>=0.8.0,<1.0.0"
USER jovyan

# Папка ./notebooks монтируется в /home/jovyan/work через docker-compose.yml
