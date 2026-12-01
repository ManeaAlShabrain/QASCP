FROM postgres@sha256:68e33adb18d9962952f00d5e3b8644305e10e375f98dd652bf6ee6a1836314ba
# Original QASCP recipe: signed, hash-frozen security update; remove the old Go
# privilege-drop binary and use the maintained native UID/GID dropper instead.
COPY *.apk /tmp/qascp-inputs/
COPY *.LICENSE /usr/share/doc/qascp-test-image/
COPY *.NOTICE /usr/share/doc/qascp-test-image/
RUN apk add --no-network /tmp/qascp-inputs/libxml2-2.13.9-r5.apk /tmp/qascp-inputs/su-exec-0.3-r0.apk /tmp/qascp-inputs/libcrypto3-3.5.10-r0.apk /tmp/qascp-inputs/libssl3-3.5.10-r0.apk /tmp/qascp-inputs/busybox-1.37.0-r32.apk /tmp/qascp-inputs/busybox-binsh-1.37.0-r32.apk /tmp/qascp-inputs/ssl_client-1.37.0-r32.apk \
    && rm /usr/local/bin/gosu \
    && rm /tmp/qascp-inputs/*.apk
# Keep the removal whiteout in its own layer so image analyzers invalidate the
# prior Go executable metadata before the required path becomes a native link.
RUN ln -s /sbin/su-exec /usr/local/bin/gosu
ENV GOSU_VERSION=su-exec-0.3-r0
LABEL org.opencontainers.image.description="QASCP internal test PostgreSQL; libxml2 patched and gosu replaced by native su-exec"
