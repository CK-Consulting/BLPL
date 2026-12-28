# The backend image for the public demo (docs/demo-site.md). Built from the
# repository root:
#
#     docker build -f app/demo/Dockerfile -t blpl-demo-backend .
#
# It is not app/backend/Dockerfile with a flag, because the demo is on the open
# internet and wants less in it: nothing is installed with apt, there is no
# compiler, no pip, no Java and no Freerouting (the pipeline routes with KiCad
# Routing Tools), and the KiCad libraries are inside the image so that no
# container needs anything mounted from the host. The code it runs is the same,
# at the same paths.

# Python packages, built in an image that has pip so the final one need not.
# trixie and 3.13 are what kicad/kicad:10.0.0 is made of; the wheels are
# compiled for exactly that interpreter.
FROM python:3.13-slim-trixie AS packages
COPY app/backend/requirements.txt /tmp/requirements.txt
RUN python -m venv /opt/blpl-venv \
 && /opt/blpl-venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt \
        "pyyaml>=6.0" "jsonschema>=4.21" "markdown-it-py>=3.0" "pdfplumber>=0.11" \
        "openai>=1.0" "numpy>=1.22" "scipy>=1.7" "shapely>=2.0" \
 && /opt/blpl-venv/bin/pip uninstall -y pip

FROM kicad/kicad:10.0.0 AS app
USER root
WORKDIR /app

# --system-site-packages because pcbnew is KiCad's own module and lives in the
# system Python. --without-pip because nothing is ever installed here.
RUN python3 -m venv --without-pip --system-site-packages /opt/blpl-venv
COPY --from=packages /opt/blpl-venv/lib/python3.13/site-packages /opt/blpl-venv/lib/python3.13/site-packages
COPY --from=packages /opt/blpl-venv/bin/uvicorn /opt/blpl-venv/bin/alembic /opt/blpl-venv/bin/
ENV VIRTUAL_ENV=/opt/blpl-venv \
    PATH=/opt/blpl-venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

# The autorouter, pinned to the versions app/backend/Dockerfile pins (a test
# holds the two files together).
ARG KRT_VERSION=v0.23.1
ARG KRT_COMMIT=295f9ee197517e8323726853361eb137cc08ba9e
ARG KRT_ROUTER_SHA256=d42aa6c682e6ab42f82d2241cf5b2a333effa4ad0b58549b1305b4503ce6bf79
RUN set -eux; \
    git clone --quiet --depth 1 --branch "${KRT_VERSION}" \
        https://github.com/drandyhaas/KiCadRoutingTools /opt/kicad-routing-tools; \
    test "$(git -C /opt/kicad-routing-tools rev-parse HEAD)" = "${KRT_COMMIT}"; \
    rm -rf /opt/kicad-routing-tools/.git
ADD --checksum=sha256:${KRT_ROUTER_SHA256} --chmod=644 \
    https://github.com/drandyhaas/KiCadRoutingTools/releases/download/${KRT_VERSION}/grid_router-linux-x86_64.so \
    /opt/kicad-routing-tools/rust_router/grid_router.so

# The stock libraries: large, and they change least, so they come first.
COPY core/kicad-symbols /app/kicad-symbols
COPY core/kicad-footprints /app/kicad-footprints

COPY core/schemas /app/schemas
COPY core/kicad-happy /app/kicad-happy
COPY core/kicad-library-utils/klc-check /app/kicad-library-utils/klc-check
COPY core/kicad-library-utils/common /app/kicad-library-utils/common
COPY plugin/blpl_kicad_plugin /app/plugin/blpl_kicad_plugin
COPY core/blpl /app/blpl
COPY app/backend/alembic.ini /app/alembic.ini
COPY app/backend/alembic /app/alembic
COPY --chmod=755 app/backend/entrypoint.sh /app/entrypoint.sh
COPY app/egress/allowlist.txt app/egress/git-hosts.txt /app/egress/
COPY app/backend/app /app/app

# No `pip install -e /app`: the packages are on the path because this says so.
ENV PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    KRT_HOME=/opt/kicad-routing-tools \
    BLPL_KICAD_HAPPY=/app/kicad-happy \
    BLPL_KICAD_PLUGIN_DIR=/app/plugin \
    BLPL_PROJECTS_ROOT=/app/data/projects \
    BLPL_DATA_ROOT=/app/data \
    BLPL_DEMO=1 \
    BLPL_DEMO_SEED=/app/demo-seed \
    HOME=/tmp
# Bytecode is compiled now because the root filesystem is read-only later.
RUN python3 -m compileall -q /app/app /app/blpl /app/plugin /opt/blpl-venv/lib/python3.13/site-packages

# The demo project, taken through the whole pipeline once, so a visitor's copy
# opens on a finished board. Swapping the project is swapping the folder: this
# stage fails if the pipeline does.
FROM app AS seed
ARG BLPL_DEMO_PROJECT=app/demo/project
# Built where it will be read from: the reports and library tables it leaves name
# their files by full path, and a visitor's copy has this one replaced by its own.
COPY ${BLPL_DEMO_PROJECT} /app/demo-seed
COPY app/demo/build_seed.sh app/demo/fetch_models.py /build/
RUN bash /build/build_seed.sh /app/demo-seed /usr/share/kicad/3dmodels

FROM app
COPY --from=seed /usr/share/kicad/3dmodels /usr/share/kicad/3dmodels
COPY --from=seed /app/demo-seed /app/demo-seed
RUN mkdir -p /app/data && chown 1000:1000 /app/data
USER 1000:1000
EXPOSE 8000
ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
