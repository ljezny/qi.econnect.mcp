#!/bin/sh
# Usage: QI_FILTER=... QI_FIELDS=... ./q.sh <DSID>   (credentials from QI_USER / QI_PASS)
cd "$(dirname "$0")/../EConnect_pack" || exit 1
WINEPREFIX="$HOME/.wine-qi" WINEARCH=win64 WINEDEBUG=-all MVK_CONFIG_LOG_LEVEL=0 WINEDLLOVERRIDES="mscoree,mshtml=" \
  /opt/homebrew/bin/wine ../probe/query.exe "${QI_SERVER:-dev.qi.adaptica.cz}" "${QI_PORT:-42444}" "$1" 2>&1
