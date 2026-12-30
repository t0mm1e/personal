#!/bin/bash

# Make a list of the MD5 of every file in one or more folders on a NAS, in
# one SSH session per folder: the NAS does the work, and its connection log
# gets one login. (When rclone compares MD5s it runs md5sum over SSH once per
# file, and HugeStorage logs each of those as a login.)
#
# A folder is given as its path in the personal folder on the NAS. Where the
# NAS is and who to log in as comes from its rclone remote.
#
# The list goes to $LISTS, as "<date> <time> - <NAS> - <folder> md5.txt", one
# line per file: the MD5, two spaces, the path within the folder. It is
# complete when it has that name: while it is being made it ends in .part.
# Names are listed as they are on the NAS, also the ones that differ only in
# the way an accent is written.
#
# Usage:
#   ./make_md5_list_from_NAS.sh BRAVESTORAGE "Thomas Mac Studio/Users/thomas/Movies"
#
# Two lists of the same folder on two NASes are the same when the copy is
# complete. What is on the first but not, or not the same, on the second:
#   LC_ALL=C comm -23 <(LC_ALL=C sort "<first list>") <(LC_ALL=C sort "<second list>")
#
# Once a daily sync runs to the second NAS, files there get other names
# (.backup_<date>). Then compare only the MD5s. What is on the first and
# nowhere on the second, whatever its name:
#   awk 'NR == FNR { has[$1]; next } !($1 in has)' "<second list>" "<first list>"

LISTS="${LISTS:-$HOME/Documents/NAS lists}"

case "$1" in
	BRAVESTORAGE) REMOTE="ugreen" ;;
	GREENSTORAGE) REMOTE="greenstorage" ;;
	HugeStorage) REMOTE="hugestorage" ;;
	*) echo "Usage: $0 BRAVESTORAGE|GREENSTORAGE|HugeStorage <folder>..." >&2; exit 1 ;;
esac
NAS="$1"
shift
if [ $# -eq 0 ]; then
	echo "No folder given" >&2
	exit 1
fi

# A setting of the rclone remote, e.g. host
setting() {
	rclone config show "$REMOTE" | sed -n "s/^$1 = //p"
}
HOST=$(setting host)
USER_ON_NAS=$(setting user)
PORT=$(setting port)
if [ -z "$HOST" ] || [ -z "$USER_ON_NAS" ]; then
	echo "rclone remote $REMOTE has no host or user" >&2
	exit 1
fi

mkdir -p "$LISTS"

for folder in "$@"; do
	list="$LISTS/$(date '+%Y-%m-%d %H.%M') - $NAS - ${folder//\//_} md5.txt"
	# \$HOME is the personal folder on the NAS, printf %q quotes the path for
	# the shell there
	if ssh -p "${PORT:-22}" -o ServerAliveInterval=60 "$USER_ON_NAS@$HOST" \
		"cd \"\$HOME\"/$(printf %q "$folder") && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 -r md5sum" \
		> "$list.part"
	then
		mv -n "$list.part" "$list"
		echo "$(wc -l < "$list" | tr -d ' ') files in $list"
	else
		echo "$NAS $folder: list not complete, see $list.part" >&2
	fi
done
