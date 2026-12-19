#!/bin/bash

# Copy all Voice Memos recordings to a NAS (NAS and SHARE below), then flush
# them from Voice Memos on every device.
#
# The files in Recordings are only this Mac's copy. Voice Memos keeps its own
# list in CloudRecordings.db and syncs that with iCloud, so removing files here
# would free nothing on the iPhones. This script never touches them. The flush
# is done by Voice Memos itself, through a shortcut to make once in
# Shortcuts.app, named "Flush VoiceMemos":
#
#   Adjust Date        Subtract 2 days from Current Date
#   Find Recordings    where Creation Date is before Adjusted Date
#   Delete Recordings  Recordings
#
# The recordings then go to Recently Deleted. The space is free once they are
# gone from there too: see Clear Deleted in the settings of Voice Memos.
#
# Nothing is flushed unless every recording is complete on this Mac and has an
# identical copy (MD5) on the NAS. Without the shortcut, the script only
# copies.
#
# Extra rclone flags are passed on, e.g.:
#   ./rclone_iCloud_VoiceMemos_to_HUGESTORAGE.sh --dry-run

set -x -v

SRC="$HOME/Library/Group Containers/group.com.apple.VoiceMemos.shared/Recordings"
NAS="HugeStorage"
SHARE="home"
URL="smb://thomas@${NAS}._smb._tcp.local/${SHARE}"
LOG="$HOME/Documents/scripts/logs/rclone_iCloud_VoiceMemos_to_HUGESTORAGE.log"
SHORTCUT="Flush VoiceMemos"

stop() {
	echo "$1. Nothing flushed." >&2
	exit 1
}

# Find the share by server name, not by its /Volumes name: macOS picks that
# name when it mounts, so it can change (personal_folder-1, home-1).
find_mount() {
	mount | grep -i "@${NAS}[^/]*/${SHARE} on " \
		| sed -E 's#^//[^ ]+ on (.*) \(smbfs.*#\1#' | head -1
}

MOUNT=$(find_mount)
if [ -z "$MOUNT" ]; then
	osascript -e "mount volume \"$URL\"" >/dev/null
	MOUNT=$(find_mount)
fi
DST="$MOUNT/VoiceMemos"
if [ -z "$MOUNT" ] || [ ! -d "$DST" ]; then
	stop "$NAS $SHARE/VoiceMemos not found"
fi

mkdir -p "$(dirname "$LOG")"

# A file that would be overwritten on the NAS is kept as <name>.backup_<date>
copy() {
	rclone copy \
		"$SRC" "$DST" \
		--exclude ".*" \
		--exclude ".*/**" \
		--exclude "/CloudRecordings.db*" \
		--suffix ".backup_$(date +%Y-%m-%d_%H%M)" \
		--log-file "$LOG" \
		--progress \
		--verbose \
		"$@"
}

# Recordings in the database $1 that are not on the NAS
missing() {
	local paths
	paths=$(sqlite3 -readonly "$1" \
		"SELECT ZPATH FROM ZCLOUDRECORDING WHERE ZPATH IS NOT NULL") || return
	LC_ALL=C comm -23 <(LC_ALL=C sort <<<"$paths") <(ls "$DST" | LC_ALL=C sort)
}

# Compare everything by MD5, copy what is missing or different
copy --checksum "$@" || stop "Copy not complete"

case " $*" in
	*" --dry-run"* | *" -n"*) exit ;;
esac

# Copy what came in while that was running
copy --ignore-existing || stop "Copy not complete"

# Titles are only in the database, so keep a copy of it with the recordings
DB="$(mktemp -d)/CloudRecordings.db"
sqlite3 -readonly "$SRC/CloudRecordings.db" "VACUUM INTO '$DB'" \
	&& mkdir -p "$DST/database" \
	&& cp "$DB" "$DST/database/$(date '+%Y-%m-%d %H.%M') - CloudRecordings.db" \
	|| stop "Database not saved"

INCOMPLETE=$(sqlite3 "$DB" "
	SELECT datetime(ZDATE + 978307200, 'unixepoch', 'localtime'), ZENCRYPTEDTITLE,
		CAST(coalesce(ZLOCALDURATION, 0) AS INT) || ' of '
			|| CAST(ZDURATION AS INT) || ' seconds on this Mac'
	FROM ZCLOUDRECORDING
	WHERE ZEVICTIONDATE IS NULL
		AND (ZDURATION > coalesce(ZLOCALDURATION, 0) + 5
			OR (ZDURATION > 0 AND ZPATH IS NULL))") || stop "Database not readable"
[ -z "$INCOMPLETE" ] || stop "Incomplete recordings:
$INCOMPLETE
Play them, then keep or delete them by hand"

MISSING=$(missing "$DB") || stop "Database not readable"
[ -z "$MISSING" ] || stop "Not on $NAS yet:
$MISSING
Run this script again"

if ! shortcuts list | grep -qxF "$SHORTCUT"; then
	echo "Everything is on $NAS. Nothing flushed: no shortcut named $SHORTCUT."
	exit
fi

shortcuts run "$SHORTCUT"

# A flushed recording stays in Recordings until Recently Deleted is emptied, so
# this still saves one that came in just before the flush
copy --ignore-existing

MISSING=$(missing "$SRC/CloudRecordings.db")
[ -z "$MISSING" ] || echo "Not on $NAS yet, run this script again:
$MISSING" >&2

sqlite3 -readonly "$SRC/CloudRecordings.db" "
	SELECT (count(*) - count(ZEVICTIONDATE)) || ' recordings in Voice Memos, '
		|| count(ZEVICTIONDATE) || ' in Recently Deleted'
	FROM ZCLOUDRECORDING"
