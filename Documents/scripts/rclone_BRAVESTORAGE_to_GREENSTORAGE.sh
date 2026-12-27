#!/bin/bash

# Copy the Mac Studio backup and Audio Hijack v2 on BRAVESTORAGE to
# GREENSTORAGE, from NAS to NAS, so that they stay at hand when the disks of
# BRAVESTORAGE go into storage.
#
# This is rclone copy: nothing is removed on either NAS. A file that is
# already on GREENSTORAGE but differs is kept there as <name>.backup_<date>.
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
# copied, as they are. This Mac shows such a pair as one name on an SMB share,
# so this copy has to go over SFTP.
#
# BRAVESTORAGE now and then answers "directory not found" for a folder that
# is there, when rclone asks for many folders at the same time: in 3 of 4
# tries with 8 checkers, in none with 2. Hence --checkers 2, and no more
# than the usual 4 transfers.
#
# When the copy is done, run it once more with --checksum: that compares
# everything by MD5 and copies what is missing or different. A run that ends
# without errors means GREENSTORAGE has it all.
#
# Extra rclone flags are passed on, e.g.:
#   ./rclone_BRAVESTORAGE_to_GREENSTORAGE.sh --dry-run
#   ./rclone_BRAVESTORAGE_to_GREENSTORAGE.sh --checksum

set -x -v

# Folders in the personal folder, with the same path on both NASes
FOLDERS=(
	"Thomas Mac Studio/Users/thomas/Movies"
	"Thomas Mac Studio/Users/thomas/Documents"
	"Thomas Mac Studio/Users/thomas/Downloads"
	"Thomas Mac Studio/Users/thomas/Desktop"
	"Audio Hijack v2"
)
LOG="$HOME/Documents/scripts/logs/rclone_BRAVESTORAGE_to_GREENSTORAGE.log"

mkdir -p "$(dirname "$LOG")"

for folder in "${FOLDERS[@]}"; do
	RCLONE_CONFIG_UGREEN_PATH_OVERRIDE="/home/t0mm2e/$folder" \
	RCLONE_CONFIG_GREENSTORAGE_PATH_OVERRIDE="/home/t0mm1e/$folder" \
	rclone copy \
		"ugreen:/home/$folder" "greenstorage:/home/$folder" \
		--suffix ".backup_$(date +%Y-%m-%d_%H%M)" \
		--checkers 2 \
		--no-unicode-normalization \
		--log-file "$LOG" \
		--progress \
		--verbose \
		"$@"
done
