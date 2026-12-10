# syntax=docker/dockerfile:1
# pyspecan's web view in a container, from the released wheels on PyPI (nothing is compiled, and nothing here is copied in)
#
#   docker build -t pyspecan .
#
#   docker run --rm -p 127.0.0.1:8000:8000 -v "$PWD:/data" pyspecan          files: mount them at /data, then
#                                                                            open http://127.0.0.1:8000
#
# Arguments after the image name replace all of the default ones, so keep `-v web --host 0.0.0.0`:
#
#   docker run --rm -p 127.0.0.1:8000:8000 --device /dev/bus/usb pyspecan -v web --host 0.0.0.0 -s live -d hackrf
#   docker run --rm -it -v "$PWD:/data" pyspecan -v cui -s file -f capture.cf32      the console view
#
# There is no login: publish the port on 127.0.0.1 unless everyone who can reach it may use the radio and the files.
# --user "$(id -u):$(id -g)" makes recordings yours.
ARG PYTHON_VERSION=3.13
ARG DEBIAN=trixie
# The releases installed: change them together (--build-arg).
# rpps 0.10.1 names sample formats as pysdrlib did before 0.9 ("ci16t"), though it does not refuse a newer one
ARG PYSPECAN_VERSION=0.8.1
ARG RPPS_VERSION=0.10.1
ARG PYSDRLIB="<0.9"

FROM python:${PYTHON_VERSION}-slim-${DEBIAN}
# (a home any --user can write: caches, and the images a USRP or bladeRF downloads)
RUN useradd --uid 1000 --create-home pyspecan \
    && install -d -o pyspecan -g pyspecan /data /home/pyspecan/.cache \
    && chmod 1777 /home/pyspecan /home/pyspecan/.cache
ENV HOME=/home/pyspecan PYTHONUNBUFFERED=1
ARG PYSPECAN_VERSION RPPS_VERSION PYSDRLIB
# (--only-binary: no wheel is an error, not a build without the kernels)
RUN pip install --no-cache-dir --only-binary=rpps,pysdrlib \
        "pyspecan[web]==${PYSPECAN_VERSION}" "rpps==${RPPS_VERSION}" "pysdrlib[remote]${PYSDRLIB}" \
    && python -c "import pyspecan, rpps._native"
USER pyspecan
WORKDIR /data
EXPOSE 8000
ENTRYPOINT ["python", "-m", "pyspecan"]
# (--root: the page's file picker and its recordings stay in /data)
CMD ["-v", "web", "--host", "0.0.0.0", "--root", "/data"]
