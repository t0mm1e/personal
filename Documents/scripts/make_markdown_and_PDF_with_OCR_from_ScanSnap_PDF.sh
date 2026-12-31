#!/bin/bash

# Make Markdown, and a PDF with OCR, from a scanned PDF, all under one title.
# A scan comes out of the ScanSnap as <date>_<something>.pdf. This does what
# was done by hand before: give the scan the title, and make the other two
# from it, next to it:
#
#   <title>.pdf              the scan itself, renamed
#   <title>, with OCR.pdf    made by ocrmypdf
#   <title>/<title>.md       made by marker_single, in a folder with the
#                            pictures it found and its _meta.json
#
# Usage:
#   ./make_markdown_and_PDF_with_OCR_from_ScanSnap_PDF.sh <scan.pdf> "<title>" [<language>]
#   ./make_markdown_and_PDF_with_OCR_from_ScanSnap_PDF.sh 20261231_xyz.pdf "2026-12-31 Some Book - Some Author"
#   ./make_markdown_and_PDF_with_OCR_from_ScanSnap_PDF.sh 20261231_xyz.pdf "2026-12-31 Een Boek - Een Schrijver" nld
#
# The language is for ocrmypdf, by its tesseract name: eng if it is left
# out, nld for a Dutch book, nld+eng for both. marker_single needs none.
#
# Nothing is overwritten and nothing is cleaned up. What is already there is
# left as it is, so after a run that broke off, the same command goes on
# where it stopped.
#
# https://claude.ai/chat/1c950dc1-b138-3a9c-a9dd-466598d55110

set -e

SRC="$1"
TITLE="${2%.pdf}"	# the title, also when it is given as a file name
OCR_LANGUAGE="${3:-eng}"
if [ $# -lt 2 ] || [ $# -gt 3 ] || [ -z "$TITLE" ]; then
	echo "Usage: $0 <scan.pdf> <title> [<language>]" >&2
	exit 1
fi

DIR="$(dirname "$SRC")"
PDF="$DIR/$TITLE.pdf"
WITH_OCR="$DIR/$TITLE, with OCR.pdf"
MARKDOWN="$DIR/$TITLE/$TITLE.md"

# Give the scan the title, unless it has it already: from an earlier run, or
# because it was renamed by hand. (set -x; ...) shows the command that is run
if [ -f "$SRC" ] && ! [ "$SRC" -ef "$PDF" ]; then
	if [ -e "$PDF" ]; then
		echo "There already is a $PDF: nothing done" >&2
		exit 1
	fi
	(set -x; mv -n "$SRC" "$PDF")
fi
if [ ! -f "$PDF" ]; then
	echo "No such file: $SRC" >&2
	exit 1
fi

if [ -e "$WITH_OCR" ]; then
	echo "Already there, left as it is: $WITH_OCR"
else
	(set -x; ocrmypdf -l "$OCR_LANGUAGE" --deskew "$PDF" "$WITH_OCR")
fi

if [ -e "$MARKDOWN" ]; then
	echo "Already there, left as it is: $MARKDOWN"
else
	(set -x; marker_single "$PDF" --force_ocr --paginate_output --output_dir "$DIR")
fi
