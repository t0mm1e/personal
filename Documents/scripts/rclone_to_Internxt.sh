#!/bin/bash

# https://claude.ai/chat/7ebe12c2-e1a1-4335-b8c6-9043bb818e19
# https://claude.ai/chat/2cfc91ec-47e0-4d61-9263-b6bc68449e2d

set -x -v

MAPS="Movies Documents Desktop Downloads"

# Internxt lists a folder in pages of 1000 files, sorted by name. If the last name on a page
# is too long it refuses the next page ("cursor must be shorter than ...") and the list fails.
# A tiny filler file that sorts near the top moves every page boundary by one, so add fillers
# until the list works, usually 1 to 6. The *.backup_* exclude below makes rclone sync leave
# them alone.
check_list() {
	local error try
	for try in {0..20}; do
		if [ $try -gt 0 ]; then
			echo filler | rclone rcat "internxt:$1/000 filler.backup_$(date +%Y-%m-%d_%H%M%S)" || return 1
			sleep 10 # Internxt needs a moment before a new file shows up in its lists
		fi
		error=$(rclone lsf "internxt:$1" 2>&1 > /dev/null) && return 0
		echo "$error"
		[[ "$error" == *"cursor must be shorter"* ]] || return 1
	done
	return 1
}

for map in $MAPS; do
	# rclone treats a destination it can't list as empty and uploads everything again
	if ! check_list "$map"; then
		echo "Lijst van $map komt niet binnen, overgeslagen"
		continue
	fi
	# Folders that are complete on Internxt and no longer change, one pattern per line
	skip=()
	if [ -f ~/.config/rclone/internxt_skip_$map.txt ]; then
		skip=(--exclude-from ~/.config/rclone/internxt_skip_$map.txt)
	fi
	rclone sync \
		~/$map internxt:$map \
		"${skip[@]}" \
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
                --min-size 1B \
                --links \
		--retries 1 \
		--progress \
		--verbose
done
