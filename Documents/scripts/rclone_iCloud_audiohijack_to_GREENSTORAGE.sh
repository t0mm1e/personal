#!/bin/bash

# Move finished Audio Hijack recordings from iCloud Drive to GREENSTORAGE.
#
# rclone instead of rsync: --min-age and the lsof check skip the recording
# in progress, a source file is only deleted once its copy on the NAS is
# complete with matching size and MD5, and a file that would be overwritten
# on the NAS is kept as <name>.backup_<date>.
#
# Extra rclone flags are passed on, e.g.:
#   ./rclone_iCloud_audiohijack_to_GREENSTORAGE.sh --dry-run

set -x -v

SRC="$HOME/Library/Mobile Documents/com~apple~CloudDocs/Audio Hijack"
SHARE="smb://t0mm1e@GREENSTORAGE._smb._tcp.local/personal_folder"
LOG="$HOME/Documents/scripts/logs/rclone_iCloud_audiohijack_to_GREENSTORAGE.log"

# Find the share by server name, not by its /Volumes name: with both UGREENs
# mounted, personal_folder and personal_folder-1 can swap.
find_mount() {
	mount | grep -i '@GREENSTORAGE[^/]*/personal_folder on ' \
		| sed -E 's#^//[^ ]+ on (.*) \(smbfs.*#\1#' | head -1
}

MOUNT=$(find_mount)
if [ -z "$MOUNT" ]; then
	osascript -e "mount volume \"$SHARE\"" >/dev/null
	MOUNT=$(find_mount)
fi
DST="$MOUNT/Audio Hijack"
if [ -z "$MOUNT" ] || [ ! -d "$DST" ]; then
	echo "GREENSTORAGE personal_folder/Audio Hijack not found, nothing moved" >&2
	exit 1
fi

# Never move a file that a process still has open (the recording in progress)
OPEN=()
while IFS= read -r path; do
	OPEN+=(--exclude "/$(basename "$path" | sed 's/[][*?{}\\]/\\&/g')")
done < <(lsof -Fn +d "$SRC" 2>/dev/null | sed -n 's/^n//p')

mkdir -p "$(dirname "$LOG")"

rclone move \
	"$SRC" "$DST" \
	--exclude ".*" \
	--exclude ".*/**" \
	"${OPEN[@]}" \
	--min-age 5m \
	--checksum \
	--suffix ".backup_$(date +%Y-%m-%d_%H%M)" \
	--log-file "$LOG" \
	--progress \
	--verbose \
	"$@"
