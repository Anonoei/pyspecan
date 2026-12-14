# Docker

The files in the repository's `docker/` folder run pyspecan's [web view](server.md) in a container on a Linux host. By
default the image installs the released wheels from PyPI (x86_64 and aarch64), the DSP plots' rpps included; it can
also be [built from a checkout](#building-from-source). pyspecan runs as an ordinary user (`pyspecan`, uid 1000), in
`/data`.

Docker on macOS and Windows runs containers in a virtual machine, which USB radios don't reach by themselves.

## Files

No radio is needed. From the `docker/` folder of a copy of the repository:

```
docker build -t pyspecan .
docker run --rm -p 127.0.0.1:8000:8000 -v ./:/data pyspecan      # then open http://127.0.0.1:8000
docker run --rm -it -v ./:/data pyspecan -v cui -s file -f capture.cf32       # the console view
```

The entry point is `python -m pyspecan`, so what follows the image's name is its options. Giving any replaces all of the
default ones (`-v web --host 0.0.0.0 --root /data`): keep those for the web view. Mount the files at `/data`, and run as
yourself (`--user "$(id -u):$(id -g)"`) so that what is written belongs to you.

## A radio

`compose.yaml` runs the analyzer on a radio. Once on the host, so that the container's user may open it:

```
docker compose build
docker compose run --rm -T --entrypoint pysdrlib pyspecan udev --group plugdev | sudo tee /etc/udev/rules.d/60-pysdrlib.rules
sudo udevadm control --reload-rules      # then replug
getent group plugdev                     # its number: 46 on Debian and Ubuntu, what compose.yaml has
mkdir data                               # uid 1000's: if yours is another, sudo chown 1000 data
```

A host with no `plugdev` group: `sudo groupadd plugdev` first. If the number isn't 46, put it under `group_add` in
`compose.yaml`. Set your radio, center frequency and sample rate in the `command` there. Then:

```
docker compose up -d                          # start it, then open http://127.0.0.1:8000
docker compose run --rm pyspecan --list       # the radios the container sees
docker compose logs -f                        # what it is doing
docker compose down                           # stop
```

A radio has one user at a time: stop whatever on the host holds it first. Recordings go to `docker/data/`.

The container is given the host's USB bus (`/dev/bus/usb` and the rule for major number 189). `--device` is not enough
for a radio that comes back with a new number, as some do once their firmware is loaded.

### FPGA images

USRPs, and bladeRFs with no FPGA image in flash, load one from the host. They go into the `cache` volume:

```
docker compose run --rm --entrypoint pysdrlib pyspecan images      # what the attached radios need
```

### A radio on a pysdrlib server

No USB is needed: name the server in the command, and drop `/dev/bus/usb`, `device_cgroup_rules` and `group_add`.

```yaml
    command: ["-v", "web", "--host", "0.0.0.0", "--root", "/data", "-s", "live", "-d", "radiohost/hackrf"]
```

The container's pysdrlib has to be able to talk to the server's: run the same minor version on both. A server on the
host itself is reached with `network_mode: host`, as `127.0.0.1`; `ports:` then goes, and `--host` decides who can open
the page.

## The network

`compose.yaml` publishes the page to this machine only. **There is no login**: dropping `127.0.0.1:` lets whoever can
reach the host retune the radio and open the files in `/data` (Docker publishes ports ahead of the host's firewall
rules). [Who can reach it](server.md#who-can-reach-it) has the other ways, a reverse proxy among them.

## Building from source

`Dockerfile.source` installs the checkout in place of the release, and `compose.source.yaml` makes the analyzer use it:

```
docker compose -f compose.yaml -f compose.source.yaml up -d --build      # as above
docker build -f Dockerfile.source -t pyspecan:source ..                  # only the image
```

Give both `-f` files to later `docker compose` commands too, or they act on the release's image. The build context holds
only what the package is built from (`Dockerfile.source.dockerignore`).

## The image

Each release's image is published to `ghcr.io/anonoei/pyspecan` and `anonoei/pyspecan` on Docker Hub (tags `X.Y.Z` and `latest`, for amd64 and arm64):
`docker run --rm ghcr.io/anonoei/pyspecan --list`. `docker compose` builds the same image from the `Dockerfile` the first time
(`--build-arg PYSPECAN_VERSION=X.Y.Z` for another release).

| To | Run |
| --- | --- |
| Build or rebuild it | `docker compose build` |
| Move to another release | Pass `--build-arg PYSPECAN_VERSION=X.Y.Z` or change it in the `Dockerfile`, `docker compose build --pull`, then `docker compose up -d` |
| Move it to a machine without internet | `docker save pyspecan:release \| ssh HOST docker load` |
