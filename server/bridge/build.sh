#!/bin/sh
# Build the Windows worker with the mingw cross-compiler.
cd "$(dirname "$0")" && /opt/homebrew/bin/x86_64-w64-mingw32-gcc -O2 -Wall -municode -o qi-bridge.exe qi-bridge.c
