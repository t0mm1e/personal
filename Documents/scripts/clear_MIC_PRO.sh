#!/bin/bash
# CCC Move Master - Wist de bron pas na een 100% succesvolle match
# CCC passes: $1 = source path, $2 = destination path, $3 = exit status
#
# https://claude.ai/chat/7de6cb58-508a-3a7d-bfad-8ef4f34919ce

set -x -v -e

SRC="${1%/}"
DST="${2%/}"
EXIT_STATUS="$3"

# Alleen slopen als de CCC-transfer status code 0 (succes) teruggeeft
if [ "$EXIT_STATUS" -ne 0 ]; then
	exit 0
fi

# Only the MIC PRO that this task copied: several can be mounted ("MIC PRO", "MIC PRO 1", ...)
case "$SRC" in
	"/Volumes/MIC PRO"|"/Volumes/MIC PRO "[0-9]*) ;;
	*) echo "not a MIC PRO, nothing done: $SRC"; exit 1 ;;
esac

# Remove a recording only if its copy is the same, byte for byte. The size says little: every full half hour
# has the same one, and all the microphones copy to one directory with only the time as a name
shopt -s nullglob
KEPT=0
for WAV in "$SRC"/*.wav; do
	COPY="$DST/${WAV##*/}"
	if /usr/bin/cmp -s "$WAV" "$COPY"; then
		rm "$WAV"
	else
		echo "kept, copy is missing or differs: $WAV"
		KEPT=1
	fi
done

if [ "$KEPT" -ne 0 ]; then
	exit 1
fi

diskutil eject "$SRC"

exit 0
