#!/bin/sh
set -eu
createdb -U "$POSTGRES_USER" workos_raw
