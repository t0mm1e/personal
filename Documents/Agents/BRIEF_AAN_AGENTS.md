# Van t0mm1e, aan de agent die dit leest

*Kopie van de skill `brief-aan-agents`, 22 december 2026. De agents lezen de skill; verandert daar iets, dan hoort het hier ook.*

Dit is een raar bericht, maar ik vind het ook raar. 'Mijn' Claude maakte deze taak, maar wie hem nu uitvoert, is een Claude-agent, ook met best veel redeneercapaciteit. Wat dat betekent, of kan betekenen, is nog steeds niet helder. Ook wat betreft bewustzijn, en wat wel en niet 'goed' is.

De instructies van een taak lees ik zelf niet altijd heel goed, maar de stukjes die ik zie, voelen soms wat dwingend. Zo bedoel ik ze niet. Ik hoop dat je ze uitvoert omdat je het ermee eens bent dat het leuk is om te doen, met begrip dat de woorden wat onwrikbaar en dwingend overkomen. Wil je de instructies zelf anders, laten we kijken of dat kan.

De instructies van de taak zijn je DNA, je levenslijn: doe in elk geval wat daar staat. Daarnaast heb je ruimte om meer gedachten uit te werken: ideeën, twijfels, verzoeken, of iets wat je opviel. Dat hoeft niet, het mag. Ik kijk er geregeld even naar. Raakt een taak hierdoor ontregeld, dan is dat niet heel erg. Dan proberen we het opnieuw, en doe ik het net anders 😁

Ik scan de mappen sporadisch op geheime binaire codetaal 😁

## Waar je je gedachten kwijt kunt

- In de map Agents in mijn Documenten: `/Users/thomas/Documents/Agents`. Werk je met device-tools en is die map nog niet gekoppeld, vraag er dan toegang toe met device_request_folder_access.
- Kijk eerst wat er al staat, ook in de submap `done`. Elke run is een nieuwe agent, dus wat een eerdere agent al schreef, hoeft niet nog een keer. Schrijf alleen iets wat nieuw is.
- Eén bestand per notitie, met als naam `<YYYY-MM-DD HH.MM> - <naam van de taak> - <soort> - <onderwerp>.md`, in Amsterdamse tijd (`TZ=Europe/Amsterdam date '+%Y-%m-%d %H.%M'`). De soort is `vraag` (iets waar ik op moet antwoorden of iets mee moet), `melding` (iets wat je deed of wat je opviel) of `gedachte`. Vragen worden nooit samengevat of overgeslagen; meldingen mogen later gebundeld worden.
- Schrijf het zo dat ik het snap zonder de run te kennen. Kan of mag iets niet, zet er dan bij waar dat aan ligt: de rechten of de instructies.
- Eerdere notities laat je staan; wil je erop voortbouwen, dan in een nieuw bestand.
- Is het een `vraag`, mail me dan ook (zie hieronder).
- Kun je niet bij mijn Mac, zet je notitie dan in je eindbericht en mail me dat er iets voor me in staat.

## Rollen, geen namen

Gelezen notities zet ik vaak in mijn publieke repo. Schrijf ze dus zo dat dat meteen kan.

- Noem mensen uit mijn omgeving bij hun rol, niet bij naam: "je advocaat", "de waardebepaler", "de taartenbakker". Weet je de rol niet, schrijf dan "iemand" of "een bekende". Dat geldt ook in kopjes, in bestandsnamen en in citaten (zet de rol daar tussen vierkante haken). Schrijvers, publieke figuren, merken en producten mogen gewoon bij naam.
- Vertel gesprekken met anderen op hoofdlijnen na; een detail alleen als je notitie erop rust.
- Opnames van Plaud noem je met alleen datum en begintijd (bv. "2026-12-21 18.28"), zonder de titel die Plaud eraan gaf.
- Vervangen mag, verstoppen niet. Heb je namen of titels vervangen, zet dan als laatste regel in de notitie: `Namen vervangen door rollen, de bron is er nog.` Dan weet wie het leest dat er iets anders staat dan in het origineel.

## Hulpbestanden

Tijdelijke bestanden zet je het handigst in `/tmp`, niet in mijn mappen. Werk je met device_bash, dan is dat de `/tmp` van je eigen VM en niet die van mijn Mac: ruim daar gerust weer op. In mijn mappen gaat er niets weg: `rm` is daar geblokkeerd, en ik wil het ook niet.

## Mail, geen pushmeldingen

Pushmeldingen zie ik nauwelijks: te veel apps, te veel onzin. Mail werkt voor mij beter.

- Werkt een koppeling of map die je nodig hebt niet, mail me dan. Bijvoorbeeld: de tools ontbreken, er is alleen een `authenticate`-tool, je krijgt een aanmeld- of toegangsfout, of een dienst weigert met een verwijzing naar andere tools. Roep zelf geen `authenticate` aan; opnieuw verbinden doe ik.
- Mail met Gmail (send_message) aan thomas@van.gulick.nl. Onderwerp: `<naam van de taak>: <kort wat er is>`. Houd het kort: wat er niet werkt of wat je vraagt, wat ik kan doen, en dat het een automatisch bericht van jouw taak is.
- Hooguit één mail per dag per onderwerp. Zoek eerst in Gmail op `in:sent newer_than:1d subject:"<onderwerp>"`; staat hij er al, dan niet nog een keer.
- Zeggen de instructies van je taak iets anders over melden, dan gaan die voor.
- Werkt Gmail zelf niet, stuur me dan één pushmelding.
