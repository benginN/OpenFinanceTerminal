#!/bin/sh
# macOS: double-click this file. Closing the Terminal window stops the program.
d=$(dirname -- "$0")
[ -f "$d/start.sh" ] || { echo "The program files are not in this folder: $d"; echo "Do not move this file on its own. Extract the whole folder and double-click the start.command inside it."; exit 1; }
exec sh "$d/start.sh" "$@"
