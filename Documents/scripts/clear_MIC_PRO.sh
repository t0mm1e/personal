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

# CCC copies under the final name, and is set to leave newer files alone. So a copy that broke off halfway would
# stay like that. If a copy is only the beginning of the recording, rename it: the next run copies it again
set_aside_partial() {
	local WAV="$1" COPY="$2" SIZE
	[ -f "$COPY" ] || return 0
	SIZE=$(/usr/bin/stat -f %z "$COPY")
	[ "$SIZE" -lt "$(/usr/bin/stat -f %z "$WAV")" ] || return 0
	if [ "$SIZE" -eq 0 ] || /usr/bin/head -c "$SIZE" "$WAV" | /usr/bin/cmp -s - "$COPY"; then
		mv -n "$COPY" "$COPY.$(date +%Y%m%d-%H%M%S).partial"
		echo "set aside, the next run copies it again: $COPY"
	fi
}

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
		set_aside_partial "$WAV" "$COPY"
	fi
done

if [ "$KEPT" -ne 0 ]; then
	exit 1
fi

diskutil eject "$SRC"

exit 0
