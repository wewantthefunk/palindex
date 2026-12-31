#!/bin/sh
# Build the index inside Docker. Each folder in data/list.idx is mounted
# read-only under /host, so it can't hide the container's own files (/usr, say).
set -eu
cd "$(dirname "$0")"
image=${1:-palindex-api}

if [ ! -s data/list.idx ]; then
    echo "data/list.idx is missing or empty. Add one folder per line first." >&2
    exit 1
fi

set --
while read -r folder || [ -n "$folder" ]; do
    [ -n "$folder" ] || continue
    case $folder in
        /*) ;;
        *) echo "Use a full path in data/list.idx for Docker: $folder" >&2; exit 1 ;;
    esac
    if [ ! -d "$folder" ]; then
        echo "Folder in data/list.idx does not exist: $folder" >&2
        exit 1
    fi
    set -- "$@" --mount "type=bind,src=$folder,dst=/host$folder,readonly"
done < data/list.idx

# Run as the current user so the index files belong to them.
exec docker run --rm --network none --user "$(id -u):$(id -g)" \
    --mount "type=bind,src=$PWD/data,dst=/data" \
    -e PALINDEX_SCAN_ROOT=/host "$@" "$image" python index.py
