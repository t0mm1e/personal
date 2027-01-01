#!/bin/bash

set -x -v

# hash problems conversation:
# https://claude.ai/chat/2cfc91ec-47e0-4d61-9263-b6bc68449e2d

# --timeout: BRAVESTORAGE can stand still for more than 6 minutes while btrfs
# writes everything away. With the usual 5 minutes rclone gives up by then
# and sends the whole file again.
#
# --bwlimit: BRAVESTORAGE stands still like that when data comes in faster
# than it can write away. At 150 MiB a second it keeps up.

rclone copy \
	~/tmp/Takeout ugreen:/home/Takeout \
	--sftp-path-override "/home/t0mm2e/Takeout" \
	--exclude ".DS_Store" \
	--exclude "*.backup_*" \
	--exclude "/.inProgress.nosync/**" \
	--exclude "/Boom/**" \
	--exclude "/Infuse/**" \
	--exclude "/Loom*/**" \
	--exclude "*.crdownload" \
	--exclude "*.download/**" \
	--suffix ".backup_$(date +%Y-%m-%d_%H%M)" \
	--min-age 10s \
	--timeout 1h \
	--bwlimit 150M \
	--links \
	--progress \
	--verbose
