#!/bin/bash

# --timeout: GREENSTORAGE can stand still for minutes while btrfs writes
# everything away. With the usual 5 minutes rclone can give up by then and
# send the whole file again.
#
# --bwlimit: GREENSTORAGE stands still like that when data comes in faster
# than it can write away. At 150 MiB a second it keeps up.

set -x -v

# Ctrl-C stops the whole script, not only the folder rclone is busy with
trap 'trap - INT; kill -INT $$' INT

for map in \
	.agents \
	.antigravity \
	.aws \
	.bash_history \
	.claude \
	.codeium \
	.codex \
	.config \
	.cursor \
	.grok \
	.grokbot \
	.omi \
	.openclaw \
	.ssh \
	.zprofile \
	.zsh_history \
	.zshrc \
	Desktop \
	Documents \
	Downloads \
	Movies \
; do
	rclone sync \
		~/$map greenstorage:/home/Thomas\ Mac\ Studio/Users/thomas/$map \
		--sftp-path-override "/home/t0mm1e/Thomas Mac Studio/Users/thomas/$map" \
		--exclude ".DS_Store" \
		--exclude "*.backup_*" \
		--exclude "/.inProgress.nosync/**" \
		--exclude "/Boom/**" \
		--exclude "/Infuse/**" \
		--exclude "/Loom*/**" \
		--exclude "*.crdownload" \
		--exclude "*.download/**" \
		--suffix ".backup_$(date +%Y-%m-%d_%H%M)" \
		--min-age 1m \
		--timeout 1h \
		--bwlimit 150M \
		--links \
		--progress \
		--verbose \
		"$@"
done
