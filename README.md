# Messenger meme-gruppe-arkiv

Et enkelt, søkbart arkiv for memes fra en Messenger-gruppechat, for eksempel vennegjengens eller kollektivets meme-gruppe. Last opp Metas zip-eksport av chatten, så blir alle bilder, GIF-er og videoer importert og tekst i dem OCR-skannet (norsk + engelsk), slik at du kan søke i dem.

- Søk i tekst i bilder, GIF-er og videoer (OCR med Tesseract)
- Filtrer på person, type og år, og sorter på dato eller reaksjoner
- Klikk på en meme for å se avsender, dato, reaksjoner og tekst, og for å laste ned, dele eller kopiere den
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

## Laste opp ny eksport

Veiledningen finnes også i appen, bak opplastingsknappen.

1. Gå til [Meta Kontosenter → Last ned informasjonen din](https://accountscenter.facebook.com/info_and_permissions/dyi/).
2. Velg *Noe av informasjonen* og huk av kun **Meldinger**. Velg format **JSON** og mediekvalitet **Middels**. Det holder godt for memes, gir mindre filer og fungerer fint med OCR. Bruk samme kvalitet hver gang: memes som alt finnes i arkivet hoppes over og blir ikke byttet ut med en versjon i høyere kvalitet.
3. Når eksporten er klar, last den ned og pakk den ut.
4. Finn mappa til gruppechatten under `your_facebook_activity/messages/inbox`. Den heter noe som `gruppenavn_1234…`.
5. Zip den mappa og last den opp i appen.

Appen godtar også hele eksport-zip-en uendret. Den finner `message_*.json` uansett mappestruktur, Hvis zip-en inneholder flere chatter, må du enten zippe bare gruppemappa eller sette `THREAD_MATCH`. Bare meldinger med bilde, GIF eller video lagres. Zip-filen og midlertidige filer slettes etter import.

## Innstillinger

Lag en `.env`-fil ved siden av `docker-compose.yml`. Den ligger ikke i git, så den overlever `git pull`.

```sh
APP_TITLE=Bedememes-arkiv
```

Kjør deretter `docker compose up -d` på nytt.

| Variabel       | Standard     | Beskrivelse                                                       |
|----------------|--------------|-------------------------------------------------------------------|
| `APP_TITLE`    | `Meme-arkiv` | Tittel øverst på siden og i fanen                                 |
| `PORT`         | `8080`       | Port på serveren                                                  |
| `THREAD_MATCH` | (tom)        | Del av chatnavnet som skal importeres, hvis zip-en har flere chatter |
| `OCR_WORKERS`  | maks 4       | Antall parallelle OCR-jobber                                      |
| `OCR_LANG`     | `nor+eng`    | Tesseract-språk                                                   |

## Merk

- Første import av noen hundre memes tar 10–20 minutter. Memes dukker opp etter hvert som de er skannet. Hvis containeren restartes, fortsetter skanningen.
- Over vanlig `http://` på LAN tillater ikke nettleseren å kopiere bilder til utklippstavlen eller dele dem som filer. Da kopierer *Del* og *Kopier* en lenke til memen i stedet. Over HTTPS, for eksempel bak en reverse proxy, kopieres og deles selve bildet.
- Appen har ingen innlogging og er ment for et lukket LAN.

## Backup

Alt ligger i `./data` (`memes.db`, `media/` og `thumbs/`). Kopier mappen.
