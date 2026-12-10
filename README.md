# Messenger meme-gruppe-arkiv

Et enkelt, søkbart arkiv for memes fra en Messenger-gruppechat, for eksempel vennegjengens eller kollektivets meme-gruppe. Last opp Metas zip-eksport av chatten, så blir alle bilder, GIF-er og videoer importert og tekst i dem OCR-skannet (norsk + engelsk), slik at du kan søke i dem.

- Søk i tekst i bilder, GIF-er og videoer (OCR med Tesseract)
- Filtrer på person, type og år, og sorter på dato eller reaksjoner
- Klikk på en meme for å se avsender, dato, reaksjoner og tekst, og for å laste ned eller åpne originalfilen
- Statistikkside med topplister, aktivitet over tid, hvem det lages memes om og mer
- Last opp ny eksport fra knappen øverst til høyre. Bare nye memes legges til, og reaksjoner på eksisterende memes oppdateres.

Ingen chat-data ligger i dette repoet. Alt lastes opp i den kjørende appen og lagres i `./data` på serveren.

## Kom i gang

Krever Docker med Compose-pluginen på serveren.

```sh
git clone https://github.com/tobiashellerslien/messenger-meme-gruppe-arkiv.git
cd messenger-meme-gruppe-arkiv
docker compose up -d --build
```

Åpne `http://<serverens-ip>:8080` i nettleseren.

### Oppdatere appen

```sh
git pull && docker compose up -d --build
```

Data i `./data` beholdes.

### Automatisk oppdatering

`scripts/auto-update.sh` sjekker GitHub og bygger og starter containeren på nytt når det finnes nye commits. Hvis en import pågår, venter den til neste runde. Legg den i cron (`crontab -e`) for å sjekke hvert 5. minutt:

```sh
*/5 * * * * /sti/til/messenger-meme-gruppe-arkiv/scripts/auto-update.sh >> /sti/til/messenger-meme-gruppe-arkiv/auto-update.log 2>&1
```

Brukeren må kunne kjøre `docker` uten sudo, altså være med i `docker`-gruppa.

## Laste opp ny eksport

Veiledningen finnes også i appen, bak opplastingsknappen.

1. Gå til [Meta Kontosenter → Last ned informasjonen din](https://accountscenter.facebook.com/info_and_permissions/dyi/).
2. Trykk **Opprett eksport** og velg Facebook-kontoen din fra lista.
3. Velg **Eksporter til enhet**.
4. Under **Tilpass informasjon**: fjern alle avhukingene og huk av kun **Meldinger**.
5. Velg datoperiode. Det holder å ta med perioden siden forrige opplasting. Dialogen i appen viser datoen for nyeste meme og foreslår en periode. Reaksjoner oppdateres bare på memes som er med i eksporten.
6. Velg format **JSON** og mediekvalitet **Middels**. Middels holder godt for memes, gir mindre filer og fungerer fint med OCR. Bruk samme kvalitet hver gang. Memes som alt finnes i arkivet, hoppes over og byttes ikke ut med en versjon i høyere kvalitet.
7. Trykk **Start eksport**. Når eksporten er klar (du får varsel), laster du ned zip-fila.
8. Last opp zip-fila i appen som den er. Er eksporten delt i flere zip-filer, velger du alle samtidig.

Appen finner meme-gruppa i eksporten selv:

- Er `GROUP_NAME` satt, brukes chatten med det navnet.
- Uten `GROUP_NAME` velges chatten som har memes som alt ligger i arkivet. Er det bare én chat i zip-en, brukes den.
- Etter første import husker appen chattens id, så den blir funnet selv om gruppa får nytt navn.

**Personvern:** En full eksport inneholder alle chattene dine, også private meldinger. Bare bilder, GIF-er og videoer fra meme-gruppa, med avsender, tidspunkt og reaksjoner, blir lagret. Resten blir ikke pakket ut. Zip-filene slettes så snart memene er hentet ut, før tekstskanningen starter. De slettes også hvis importen feiler eller opplastingen avbrytes. Blir containeren stoppet midt i, ryddes `data/tmp` ved neste oppstart.

Det går fortsatt an å zippe og laste opp bare mappa til gruppechatten, slik som før.

## Innstillinger

Lag en `.env`-fil ved siden av `docker-compose.yml`. Den ligger ikke i git, så den overlever `git pull`.

```sh
APP_TITLE=Bedememes-arkiv
GROUP_NAME=Bedememes
```

Kjør deretter `docker compose up -d` på nytt.

| Variabel       | Standard     | Beskrivelse                                                       |
|----------------|--------------|-------------------------------------------------------------------|
| `APP_TITLE`    | `Meme-arkiv` | Tittel øverst på siden og i fanen                                 |
| `PORT`         | `8080`       | Port på serveren                                                  |
| `GROUP_NAME`   | (tom)        | Navnet på meme-gruppa i Messenger, brukes for å finne den i eksporten |
| `NAME_ALIASES` | (tom)        | Kallenavn for statistikken, se under                              |
| `OCR_WORKERS`  | maks 4       | Antall parallelle OCR-jobber                                      |
| `OCR_LANG`     | `nor+eng`    | Tesseract-språk                                                   |

### Kallenavn i statistikken

Statistikken teller hvem det lages memes om ved å lete etter navn i teksten i memene. Fornavn og etternavn som bare én i gruppa har, telles automatisk. Et fornavn som flere deler, går til den som var den eneste med det navnet i gruppa da memen ble postet, for eksempel før den andre Daniel ble med. Ellers telles det ikke. Navn telles bare med stor forbokstav eller i store bokstaver, slik at vanlige ord ikke blir med. Kallenavn og delte fornavn legger du til selv i `.env`:

```sh
NAME_ALIASES="Ola Nordmann: Olanor, Ola; Kari Hansen: Kari, Kaka"
```

Bruk fullt navn slik det står i Messenger, kolon, og kallenavnene skilt med komma. Personene skilles med semikolon.

## Merk

- Første import av noen hundre memes tar 10–20 minutter. Memes dukker opp etter hvert som de er skannet. Hvis containeren restartes, fortsetter skanningen.
- Appen har ingen innlogging og er ment for et lukket LAN.

## Backup

Alt ligger i `./data` (`memes.db`, `media/` og `thumbs/`). Kopier mappen.
