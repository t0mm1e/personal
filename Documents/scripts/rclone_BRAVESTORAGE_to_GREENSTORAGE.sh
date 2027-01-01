#!/bin/bash

# Copy the Mac Studio backup and Audio Hijack v2 on BRAVESTORAGE to
# GREENSTORAGE, from NAS to NAS, so that they stay at hand when the disks of
# BRAVESTORAGE go into storage.
#
# This is rclone copy: nothing is removed on either NAS. A file that is
# already on GREENSTORAGE but differs is kept there as <name>.backup_<date>.
# The script can be stopped and started again, it goes on where it was.
#
# The data goes through this Mac. rclone compares size and time here, not
# MD5 (--ignore-checksum): for an MD5 it runs md5sum over SSH once per file,
# and HugeStorage writes every one of those in its connection log as a
# login, about 140 a second for small files. To compare by MD5, make a list
# on each NAS with make_md5_list_from_NAS.sh, in one session, and compare
# the lists.
#
# Both NASes show other paths over SFTP than in their shell, so each remote
# gets its own path override here, for when rclone does use the shell: one
# --sftp-path-override flag would count for both.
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
# Once rclone_to_GREENSTORAGE.sh has run, GREENSTORAGE can have a newer
# version of a file than BRAVESTORAGE. That one stays as it is (--update).
#
# Symbolic links on BRAVESTORAGE are skipped (SKIP_LINKS): 132 old ones, from
# before links were stored as .rclonelink files. Nothing gets lost by that:
# what they point to is gone, or is in the same folders and copied itself.
#
# GREENSTORAGE has an older copy of this tree, 2026-08-21_Thomas Mac Studio.
# A file that is the same there (path, size and time) is not copied again: it
# gets a second name in the new tree, as a hard link (--copy-dest with
# --sftp-copy-is-hardlink). Then it takes up space once, and it stays when one
# of the two trees goes. A later change on the Mac leaves the older tree as it
# is: rclone writes a new file and renames the one that was there.
#
# --timeout: both NASes can stand still for minutes while btrfs writes
# everything away. With the usual 5 minutes rclone gives up by then and sends
# the whole file again.
#
# --bwlimit: a NAS stands still like that when data comes in faster
# than it can write away. At 150 MiB a second it keeps up.
#
# When the copy is done, run it once more: a run that copies nothing means
# every file is on GREENSTORAGE, with the same size and time or newer.
#
# Extra rclone flags are passed on, e.g.:
#   ./rclone_BRAVESTORAGE_to_GREENSTORAGE.sh --dry-run

set -x -v

# Ctrl-C stops the whole script, not only the folder rclone is busy with
trap 'trap - INT; kill -INT $$' INT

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
	RCLONE_CONFIG_UGREEN_SKIP_LINKS=true \
	RCLONE_CONFIG_UGREEN_PATH_OVERRIDE="/home/t0mm2e/$folder" \
	RCLONE_CONFIG_GREENSTORAGE_PATH_OVERRIDE="/home/t0mm1e/$folder" \
	rclone copy \
		"ugreen:/home/$folder" "greenstorage:/home/$folder" \
		--suffix ".backup_$(date +%Y-%m-%d_%H%M)" \
		--checkers 2 \
		--timeout 1h \
		--bwlimit 150M \
		--copy-dest "greenstorage:/home/2026-08-21_$folder" \
		--sftp-copy-is-hardlink \
		--ignore-checksum \
		--update \
		--no-unicode-normalization \
		--log-file "$LOG" \
		--progress \
		--verbose \
		"$@"
done
