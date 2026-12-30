FROM python:3.12-slim-trixie
RUN sed -i 's/Components: main$/Components: main non-free non-free-firmware/' /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg intel-media-va-driver-non-free vainfo \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --chmod=644 server.py preferences.py test_cast.py /app/
RUN mkdir -p /settings && chown 65534:65534 /settings
USER 65534
CMD ["python","-Bu","server.py"]
