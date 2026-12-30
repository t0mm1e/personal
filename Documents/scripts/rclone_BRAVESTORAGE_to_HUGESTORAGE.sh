#!/bin/bash

# Copy the Mac Studio backup on BRAVESTORAGE to HugeStorage, from NAS to NAS,
# so that it stays at hand when the disks of BRAVESTORAGE go into storage.
#
# This is rclone copy: nothing is removed on either NAS. A file that is
# already on HugeStorage but differs is kept there as <name>.backup_<date>.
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
# copied, as they are.
#
# BRAVESTORAGE now and then answers "directory not found" for a folder that
# is there, when rclone asks for many folders at the same time: in 3 of 4
# tries with 8 checkers, in none with 2. Hence --checkers 2, and no more
# than the usual 4 transfers.
#
# Once rclone_to_HUGESTORAGE.sh has run, HugeStorage can have a newer version
# of a file than BRAVESTORAGE. That one stays as it is (--update).
#
# Symbolic links on BRAVESTORAGE are skipped (SKIP_LINKS): 132 old ones, from
# before links were stored as .rclonelink files. Nothing gets lost by that:
# what they point to is gone, or is in the same folders and copied itself.
#
# When the copy is done, run it once more: a run that copies nothing means
# every file is on HugeStorage, with the same size and time or newer.
#
# For the ENCODING see rclone_to_HUGESTORAGE.sh.
#
# Extra rclone flags are passed on, e.g.:
#   ./rclone_BRAVESTORAGE_to_HUGESTORAGE.sh --dry-run

set -x -v

TREE="Thomas Mac Studio/Users/thomas"
MAPS="Movies Documents Downloads Desktop"
LOG="$HOME/Documents/scripts/logs/rclone_BRAVESTORAGE_to_HUGESTORAGE.log"

mkdir -p "$(dirname "$LOG")"

for map in $MAPS; do
	RCLONE_CONFIG_UGREEN_SKIP_LINKS=true \
	RCLONE_CONFIG_UGREEN_PATH_OVERRIDE="/home/t0mm2e/$TREE/$map" \
	RCLONE_CONFIG_HUGESTORAGE_ENCODING="Slash,Dot,RightSpace,RightPeriod" \
	RCLONE_CONFIG_HUGESTORAGE_PATH_OVERRIDE="/var/services/homes/thomas/$TREE/$map" \
	rclone copy \
		"ugreen:/home/$TREE/$map" "hugestorage:/home/$TREE/$map" \
		--suffix ".backup_$(date +%Y-%m-%d_%H%M)" \
		--checkers 2 \
		--ignore-checksum \
		--update \
		--no-unicode-normalization \
		--log-file "$LOG" \
		--progress \
		--verbose \
		"$@"
done
