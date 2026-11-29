FROM postgres@sha256:68e33adb18d9962952f00d5e3b8644305e10e375f98dd652bf6ee6a1836314ba
# Original QASCP recipe: signed, hash-frozen security update; remove the old Go
# privilege-drop binary and use the maintained native UID/GID dropper instead.
COPY *.apk /tmp/qascp-inputs/
RUN apk add --no-network /tmp/qascp-inputs/libxml2-2.13.9-r5.apk /tmp/qascp-inputs/su-exec-0.3-r0.apk \
    && rm /usr/local/bin/gosu \
    && ln -s /sbin/su-exec /usr/local/bin/gosu \
    && rm /tmp/qascp-inputs/*.apk
ENV GOSU_VERSION=su-exec-0.3-r0
LABEL org.opencontainers.image.description="QASCP internal test PostgreSQL; libxml2 patched and gosu replaced by native su-exec"
