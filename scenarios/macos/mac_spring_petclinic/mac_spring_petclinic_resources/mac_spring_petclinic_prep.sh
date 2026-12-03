#!/bin/sh
# Copyright (c) Microsoft. Licensed under the MIT license.
set -eu
command -v python3 >/dev/null 2>&1 || { echo " ERROR - python3 is required on the prepared Mac"; exit 1; }
exec python3 "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)/petclinic_baseline.py" prep
