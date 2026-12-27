#!/bin/bash

# Copy the Mac Studio backup on BRAVESTORAGE to HugeStorage, from NAS to NAS,
# so that it stays at hand when the disks of BRAVESTORAGE go into storage.
#
# This is rclone copy: nothing is removed on either NAS. A file that is
# already on HugeStorage but differs is kept there as <name>.backup_<date>.
# The script can be stopped and started again, it goes on where it was.
#
# The data goes through this Mac, the MD5 of every file is compared on the
# NASes themselves. Both show other paths over SFTP than in their shell, so
# each remote gets its own path override here: one --sftp-path-override flag
# would count for both.
#
# BRAVESTORAGE has names with an accent twice: once with the accent in the
# letter (one character) and once with the accent after it (two characters).
# The two can hold different files. rclone takes them for the same name and
# would skip one of each pair, so --no-unicode-normalization is set: both are
# copied, as they are.
#
# When the copy is done, run it once more with --checksum: that compares
# everything by MD5 and copies what is missing or different. A run that
# copies nothing and ends without errors means HugeStorage has it all.
#
# Extra rclone flags are passed on, e.g.:
#   ./rclone_BRAVESTORAGE_to_HUGESTORAGE.sh --dry-run
#   ./rclone_BRAVESTORAGE_to_HUGESTORAGE.sh --checksum

set -x -v

TREE="Thomas Mac Studio/Users/thomas"
MAPS="Movies Documents Downloads Desktop"
LOG="$HOME/Documents/scripts/logs/rclone_BRAVESTORAGE_to_HUGESTORAGE.log"

mkdir -p "$(dirname "$LOG")"

for map in $MAPS; do
	RCLONE_CONFIG_UGREEN_PATH_OVERRIDE="/home/t0mm2e/$TREE/$map" \
	RCLONE_CONFIG_HUGESTORAGE_PATH_OVERRIDE="/var/services/homes/thomas/$TREE/$map" \
	rclone copy \
		"ugreen:/home/$TREE/$map" "hugestorage:/home/$TREE/$map" \
		--suffix ".backup_$(date +%Y-%m-%d_%H%M)" \
		--transfers 8 \
		--no-unicode-normalization \
		--log-file "$LOG" \
		--progress \
		--verbose \
		"$@"
done
