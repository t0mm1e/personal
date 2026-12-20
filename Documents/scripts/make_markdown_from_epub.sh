#!/bin/sh
# make_markdown_from_epub — leest een EPUB van stdin, schrijft Markdown naar stdout.
#
# gebruik:  make_markdown_from_epub < boek.epub > boek.md
#           make_markdown_from_epub --extract-media=media < boek.epub > boek.md
#
# Extra argumenten gaan ongewijzigd door naar pandoc.
# Vereist: pandoc (brew install pandoc)
#
# Waarom -f epub: vanaf stdin kan pandoc het formaat niet aan de extensie
# aflezen en neemt hij Markdown aan — dan krijg je de zip-bytes terug.
# Waarom gfm-raw_html: anders blijven <div class="..."> en <span class="...">
# van de uitgeversopmaak als ruwe HTML in de Markdown staan.
# Waarom --wrap=none: elke alinea op één regel, anders knipt pandoc op 72 tekens.

# https://claude.ai/chat/1b7744ad-e47d-48fa-86cc-a717e252e9a5

set -xv # debug
set -eu

if ! command -v pandoc >/dev/null 2>&1; then
    echo "make_markdown_from_epub: pandoc niet gevonden (brew install pandoc)" >&2
    exit 127
fi

if [ -t 0 ]; then
    echo "gebruik: make_markdown_from_epub < boek.epub > boek.md" >&2
    exit 64
fi

exec pandoc -f epub -t gfm-raw_html --wrap=none "$@"
