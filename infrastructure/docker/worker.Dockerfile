FROM 3dcitydb/citydb-tool:1.3.2@sha256:c2e367dae1ebbe7389f0c5ca55f48ccb349f7d446611fea743cbe1566394f196 AS citydb-tool
FROM python:3.12.10-slim-bookworm@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db

RUN apt-get update \
    && apt-get install -y --no-install-recommends openjdk-17-jre-headless=17.0.20+8-1~deb12u1 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 owlcity \
    && useradd --uid 10001 --gid 10001 --create-home owlcity
COPY --from=citydb-tool /opt/citydb-tool /opt/citydb-tool
RUN ln -s /opt/citydb-tool/citydb /usr/local/bin/citydb

WORKDIR /workspace
COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes --no-deps --requirement requirements.lock
COPY --chown=10001:10001 . .

# apps/api is on the path because the import job reuses app.importer rather
# than growing a second copy of the same citydb-tool orchestration.
ENV PYTHONPATH=/workspace/apps/api:/workspace/apps/worker
USER 10001:10001
