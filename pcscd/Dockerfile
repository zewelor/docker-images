ARG SOURCE_DATE_EPOCH=0
ARG ALPINE_VERSION=3.25

FROM dhi.io/alpine-base:${ALPINE_VERSION}-alpine${ALPINE_VERSION}-dev AS build
ARG ALPINE_VERSION

# The USB CCID driver is in Alpine community.
# droast ignore=DF057
RUN apk add --no-cache --repository=https://dl-cdn.alpinelinux.org/alpine/v${ALPINE_VERSION}/community pcsc-lite ccid && \
    mkdir -p /runtime/run/pcscd /runtime/etc/reader.conf.d

FROM dhi.io/alpine-base:${ALPINE_VERSION}-alpine${ALPINE_VERSION}

COPY --from=build --chown=65532:65532 /runtime/ /
COPY --from=build /usr/sbin/pcscd /usr/sbin/pcscd
COPY --from=build /usr/lib/libudev.so.1* /usr/lib/libusb-1.0.so.0* /usr/lib/
COPY --from=build /usr/lib/pcsc/drivers/ifd-ccid.bundle/ /usr/lib/pcsc/drivers/ifd-ccid.bundle/

USER 65532:65532
ENTRYPOINT ["/usr/sbin/pcscd"]
CMD ["--foreground"]
