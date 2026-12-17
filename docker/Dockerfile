# syntax=docker/dockerfile:1
# pyspecan's web view in a container, from the released wheels on PyPI: nothing is compiled (docs/guide/docker.md)
#
#   cd docker && docker compose up -d                   the analyzer on a radio (compose.yaml)
#   docker build -t pyspecan docker                     only the image
#   docker run --rm pyspecan --list                     any other pyspecan options
#
# This checkout in place of the release: Dockerfile.source
FROM python:3.13-slim-trixie
# (a home any --user can write: caches, and the images a USRP or bladeRF downloads)
RUN useradd --uid 1000 --create-home pyspecan \
    && install -d -o pyspecan -g pyspecan /data /home/pyspecan/.cache \
    && chmod 1777 /home/pyspecan /home/pyspecan/.cache
ENV HOME=/home/pyspecan PYTHONUNBUFFERED=1
WORKDIR /data
# The release installed, with the rpps (the dsp extra) and the pysdrlib it works with (the release workflow passes the
# tag's version; the default is the current one's). --only-binary: no wheel is an error, not a build without the kernels
ARG PYSPECAN_VERSION=0.9.0
RUN pip install --no-cache-dir --only-binary=rpps,pysdrlib "pyspecan[web,dsp]==$PYSPECAN_VERSION" "pysdrlib[remote]>=0.11.1" \
    && python -c "import pyspecan, rpps._native"
USER pyspecan
EXPOSE 8000
ENTRYPOINT ["python", "-m", "pyspecan"]
# (--root: the page's file picker stays in /data)
CMD ["-v", "web", "--host", "0.0.0.0", "--root", "/data"]
