FROM postgres:16-bookworm
ENV PATH="/opt/venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/opt/lab5 TZ=UTC
RUN apt-get update && apt-get install -y --no-install-recommends python3-venv ca-certificates \
    && rm -rf /var/lib/apt/lists/* && python3 -m venv /opt/venv
WORKDIR /opt/source
COPY Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/pyproject.toml Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/requirements-tested.txt Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/
COPY Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/ Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/
COPY Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/alembic/versions/*.py Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/alembic/versions/
COPY Task3/arkpz-pzpi-24-7-borysko-kyrylo-task3/pyproject.toml Task3/arkpz-pzpi-24-7-borysko-kyrylo-task3/alembic.ini Task3/arkpz-pzpi-24-7-borysko-kyrylo-task3/core-reference.json Task3/arkpz-pzpi-24-7-borysko-kyrylo-task3/
COPY Task3/arkpz-pzpi-24-7-borysko-kyrylo-task3/src/pasture_lab3/ Task3/arkpz-pzpi-24-7-borysko-kyrylo-task3/src/pasture_lab3/
COPY Task3/arkpz-pzpi-24-7-borysko-kyrylo-task3/alembic/*.py Task3/arkpz-pzpi-24-7-borysko-kyrylo-task3/alembic/
COPY Task3/arkpz-pzpi-24-7-borysko-kyrylo-task3/alembic/versions/*.py Task3/arkpz-pzpi-24-7-borysko-kyrylo-task3/alembic/versions/
RUN pip install --no-cache-dir -c Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/requirements-tested.txt \
    -e ./Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2 -e ./Task3/arkpz-pzpi-24-7-borysko-kyrylo-task3 \
    "httpx>=0.28,<1" && pip check
COPY Task5/arkpz-pzpi-24-7-borysko-kyrylo-task5/deploy/server/ /opt/lab5/
ENTRYPOINT ["python", "-m", "lab5_deploy"]
CMD ["serve"]
