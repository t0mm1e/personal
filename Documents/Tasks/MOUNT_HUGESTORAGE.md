# date: 2026-12-22 (wél exact 😉)

# Task

# Mount-checker voor `home` op HugeStorage

Een LaunchAgent op de Mac Studio die de SMB-share `home` van HugeStorage opnieuw koppelt als die is weggevallen.

## Conversations

Plaud-sync taak samenvatting (hier is hij gemaakt):
https://claude.ai/chat/e68e6ca9-3521-3aec-a27a-52cd484f3f3f

## Waarom

SMB-mounts vallen weleens weg. De Plaud-sync (zie PLAUD.md) zet zijn audio op `/Volumes/home/Plaud/audio` en moet dan wachten tot iemand `home` weer opent. Dat gebeurde in de nacht van 21 op 22 december 2026.

## Wat hij doet

launchd start hem bij het inloggen en daarna elke 5 minuten. Tussendoor draait er niets.

1. Staat `home` er nog, dan is hij klaar.
2. Reageert HugeStorage niet op poort 445 (SMB), dan is hij ook klaar. Over 5 minuten probeert hij het weer.
3. Anders koppelt hij `home` opnieuw en schrijft hij een regel in het logboek: `mounted again`, of `mount failed` met de foutmelding.

Het wachtwoord staat niet in het bestand, macOS haalt het uit de sleutelhanger.

Koppel je `home` zelf los, dan is hij dus ook binnen 5 minuten terug.

## Waar het staat

- LaunchAgent: `~/Library/LaunchAgents/nl.t0mm1e.mount-hugestorage-home.plist` (hele tekst onderaan)
- Logboek: `~/Library/Logs/mount-hugestorage-home.log`

## Bedienen

```sh
# hoe vaak gestart, en ging het goed (exit code 0)
launchctl print gui/$(id -u)/nl.t0mm1e.mount-hugestorage-home | grep -E 'runs|last exit'

# nu meteen laten kijken
launchctl kickstart gui/$(id -u)/nl.t0mm1e.mount-hugestorage-home

# stoppen tot de volgende keer inloggen
launchctl bootout gui/$(id -u)/nl.t0mm1e.mount-hugestorage-home

# weer starten (na een wijziging in de plist: eerst stoppen, dan dit)
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/nl.t0mm1e.mount-hugestorage-home.plist
```

## Alleen `home`

GREENSTORAGE en BRAVESTORAGE doen bewust niet mee. Hun mounts heten allebei `personal_folder`, en de tweede krijgt er `-1` achter. Komen ze in een andere volgorde terug, dan wisselen die namen om en schrijft een script naar de verkeerde NAS.

## Getest

Op 22 december 2026 losgekoppeld om 10:58, om 11:03 vanzelf terug. Een herstart van de Mac is nog niet getest.

## De plist

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<!-- Mounts the "home" share of HugeStorage again after macOS has dropped it.
     Does nothing while the share is mounted or the NAS is unreachable. -->
<dict>
	<key>Label</key>
	<string>nl.t0mm1e.mount-hugestorage-home</string>
	<key>ProgramArguments</key>
	<array>
		<string>/bin/sh</string>
		<string>-c</string>
		<string>
mount | grep -qi '@HugeStorage[^ ]*/home on ' &amp;&amp; exit 0
nc -z -G 3 HugeStorage.local 445 &gt;/dev/null 2&gt;&amp;1 || exit 0
if out=$(osascript -e 'mount volume "smb://thomas@HugeStorage._smb._tcp.local/home"' 2&gt;&amp;1); then
	result="mounted again"
else
	result="mount failed: $out"
fi
echo "$(date '+%Y-%m-%d %H.%M.%S') $result" &gt;&gt; "$HOME/Library/Logs/mount-hugestorage-home.log"
		</string>
	</array>
	<key>RunAtLoad</key>
	<true/>
	<key>StartInterval</key>
	<integer>300</integer>
</dict>
</plist>
```
