#!/bin/bash

# The same as rclone_to_GREENSTORAGE.sh, with two flags for HugeStorage:
#
# --ignore-checksum: for an MD5 rclone runs md5sum over SSH once per copied
# file, and HugeStorage logs every one of those as a login.
#
# --sftp-encoding: Synology renames a folder with a space or a dot at the end
# of its name, so rclone would copy it again on every run. With this flag
# that last character is stored as a lookalike on HugeStorage. rclone turns
# it back into a space or a dot when it reads the name.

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
		~/$map hugestorage:/home/Thomas\ Mac\ Studio/Users/thomas/$map \
		--sftp-path-override "/var/services/homes/thomas/Thomas Mac Studio/Users/thomas/$map" \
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
		--links \
		--ignore-checksum \
		--sftp-encoding "Slash,Dot,RightSpace,RightPeriod" \
		--progress \
		--verbose \
		"$@"
done
