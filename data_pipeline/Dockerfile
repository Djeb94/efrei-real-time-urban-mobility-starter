FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
RUN useradd --create-home --uid 10001 app

COPY data_pipeline/requirements.txt data_pipeline/requirements.txt
RUN pip install -r data_pipeline/requirements.txt

COPY starter/__init__.py starter/__init__.py
COPY starter/api/ starter/api/
COPY common/ common/
COPY database/ database/
COPY data_pipeline/ data_pipeline/

USER 10001

CMD ["python", "-m", "data_pipeline.run"]
