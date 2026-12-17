import "common.just"

# Build all images
build-all: build-borgmatic build-rsync build-tftp build-ruby build-nut build-hermes-agent build-codex

# Individual builds
build-borgmatic:
    just borgmatic/

build-rsync:
    just rsync/

build-tftp:
    just tftp/

build-ruby:
    just ruby/

build-nut:
    just nut/

build-hermes-agent:
    just hermes-agent/

build-codex:
    just codex/
